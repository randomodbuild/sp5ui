# sp5ui Wi-Fi: status, scan and connect through NetworkManager's nmcli.
#
# Everything here runs in a worker thread (WifiWorker) so Klipper's reactor
# never waits on nmcli; results come back with reactor.register_async_callback.
# Reading status and the cached scan list needs no special permission.
# Scanning on demand and changing connections need the polkit rule that
# install-wifi-permission.sh installs (the Klipper service has no desktop
# session, so NetworkManager would otherwise refuse).
#
# Passwords are only ever passed to nmcli; they are never logged, and nmcli
# errors are reported without the command line.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, subprocess, threading

NMCLI = 'nmcli'
TEMP_PREFIX = 'sp5ui-new '
CONNECT_WAIT = 45

def _run(args, timeout=15):
    """Run nmcli; returns (ok, stdout, stderr). Never raises."""
    try:
        p = subprocess.run([NMCLI] + list(args), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=timeout)
    except FileNotFoundError:
        return False, '', 'nmcli is not installed'
    except subprocess.TimeoutExpired:
        return False, '', 'nmcli timed out'
    except Exception as e:
        return False, '', 'nmcli failed: %s' % (type(e).__name__,)
    return p.returncode == 0, p.stdout, p.stderr.strip()

def split_terse(line):
    """Split one line of 'nmcli -t' output ('\\:' and '\\\\' escaped)."""
    out, cur, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == '\\' and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == ':':
            out.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append(''.join(cur))
    return out

def _rows(text, nfields):
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        f = split_terse(line)
        if len(f) >= nfields:
            rows.append(f[:nfields])
    return rows

def _security(s):
    s = (s or '').strip()
    return '' if s in ('', '--') else s

def _int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None

def wifi_device():
    ok, out, err = _run(['-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION',
                         'device'])
    if not ok:
        return None, err
    for dev, typ, state, conn in _rows(out, 4):
        if typ == 'wifi':
            return {'device': dev, 'state': state, 'connection': conn}, ''
    return None, 'no Wi-Fi adapter'

def _scan_list(dev, rescan):
    ok, out, err = _run(['-t', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device',
                         'wifi', 'list', 'ifname', dev, '--rescan',
                         'yes' if rescan else 'no'],
                        timeout=25 if rescan else 10)
    if not ok:
        return None, err
    best = {}
    for inuse, ssid, signal, sec in _rows(out, 4):
        if not ssid:
            continue                    # hidden network
        # one entry per name (several access points can share it)
        n = best.setdefault(ssid, {'ssid': ssid, 'signal': 0,
                                   'security': '', 'active': False})
        n['signal'] = max(n['signal'], _int(signal) or 0)
        n['active'] = n['active'] or inuse.strip() == '*'
        n['security'] = n['security'] or _security(sec)
    nets = sorted(best.values(), key=lambda n: (not n['active'],
                                                -n['signal'],
                                                n['ssid'].lower()))
    return nets, ''

def status():
    d, err = wifi_device()
    if d is None:
        return {'present': False, 'error': err}
    st = {'present': True, 'device': d['device'], 'enabled': True,
          'state': 'disconnected', 'ssid': '', 'signal': None,
          'security': '', 'ip': ''}
    state = d['state']
    if state.startswith('connected'):
        st['state'] = 'connected'
    elif state.startswith('connecting'):
        st['state'] = 'connecting'
    elif state == 'unavailable':
        st['enabled'] = False
    nets, err = _scan_list(d['device'], False)
    for n in nets or []:
        if n['active']:
            st.update(ssid=n['ssid'], signal=n['signal'],
                      security=n['security'])
            break
    if st['state'] != 'disconnected' and not st['ssid']:
        st['ssid'] = d['connection']
    ok, out, err = _run(['-t', '-f', 'IP4.ADDRESS', 'device', 'show',
                         d['device']])
    if ok:
        for f in _rows(out, 2):
            if f[0].startswith('IP4.ADDRESS') and f[1]:
                st['ip'] = f[1].split('/')[0]
                break
    return st

def can_change():
    ok, out, err = _run(['-t', '-f', 'PERMISSION,VALUE', 'general',
                         'permissions'])
    if not ok:
        return False
    perms = dict(_rows(out, 2))
    need = ('org.freedesktop.NetworkManager.network-control',
            'org.freedesktop.NetworkManager.settings.modify.system',
            'org.freedesktop.NetworkManager.wifi.scan')
    return all(perms.get(p) == 'yes' for p in need)

def scan(rescan=True):
    d, err = wifi_device()
    if d is None:
        return None, err
    nets, err = _scan_list(d['device'], rescan)
    if nets is None and rescan:
        # scanning may be refused without the permission: use the cache
        nets, err = _scan_list(d['device'], False)
    return nets, err

def _profiles_for(ssid):
    ok, out, err = _run(['-t', '-f', 'UUID,TYPE', 'connection', 'show'])
    uuids = []
    if not ok:
        return uuids
    for uuid, typ in _rows(out, 2):
        if typ != '802-11-wireless':
            continue
        ok, out2, err = _run(['-g', '802-11-wireless.ssid', 'connection',
                              'show', 'uuid', uuid])
        if ok and out2.strip() == ssid:
            uuids.append(uuid)
    return uuids

def _active_wifi_uuid(dev):
    ok, out, err = _run(['-t', '-f', 'UUID,TYPE,DEVICE', 'connection', 'show',
                         '--active'])
    if ok:
        for uuid, typ, device in _rows(out, 3):
            if typ == '802-11-wireless' and device == dev:
                return uuid
    return None

def friendly_error(err):
    e = (err or '').lower()
    if 'secrets were required' in e or 'no secrets' in e or \
            'psk' in e and 'invalid' in e:
        return 'Wrong password?'
    if 'not authorized' in e or 'insufficient privileges' in e or \
            'not allowed' in e:
        return 'Not allowed: run install-wifi-permission.sh'
    if 'no network with ssid' in e:
        return 'Network not found'
    if 'timed out' in e or 'timeout' in e:
        return 'Timed out'
    return (err or 'Unknown error').strip().split('\n')[-1][:60]

def connect(ssid, password, security):
    """Join ssid with a fresh profile; keep it only if it connects.

    Other profiles for the same network are removed only after the new one
    has connected. On failure the new profile is deleted and the previous
    connection is brought back up. Returns (ok, message)."""
    d, err = wifi_device()
    if d is None:
        return False, err
    dev = d['device']
    prev = _active_wifi_uuid(dev)
    name = TEMP_PREFIX + ssid
    args = ['connection', 'add', 'type', 'wifi', 'ifname', dev, 'con-name',
            name, 'ssid', ssid, 'connection.autoconnect', 'yes']
    if security:
        sae_only = 'WPA3' in security and 'WPA2' not in security \
            and 'WPA1' not in security
        args += ['wifi-sec.key-mgmt', 'sae' if sae_only else 'wpa-psk',
                 'wifi-sec.psk', password]
    ok, out, err = _run(args)
    if not ok:
        logging.info("sp5ui wifi: adding a profile for the new network"
                     " failed: %s", err)
        return False, friendly_error(err)
    uuid = None
    for word in out.replace('(', ' ').replace(')', ' ').split():
        if len(word) == 36 and word.count('-') == 4:
            uuid = word
    ref = ['uuid', uuid] if uuid else ['id', name]
    ok, out, err = _run(['--wait', str(CONNECT_WAIT), 'connection', 'up']
                        + ref, timeout=CONNECT_WAIT + 15)
    if not ok:
        logging.info("sp5ui wifi: joining the new network failed: %s", err)
        _run(['connection', 'delete'] + ref)
        if prev:
            _run(['--wait', str(CONNECT_WAIT), 'connection', 'up', 'uuid',
                  prev], timeout=CONNECT_WAIT + 15)
        return False, friendly_error(err)
    for old in _profiles_for(ssid):
        if old != uuid:
            _run(['connection', 'delete', 'uuid', old])
    _run(['connection', 'modify'] + ref + ['connection.id', ssid])
    logging.info("sp5ui wifi: connected to the new network")
    return True, ''

class WifiWorker:
    """Runs one nmcli job at a time in a thread; results go to the reactor."""
    def __init__(self, reactor):
        self.reactor = reactor
        self.lock = threading.Lock()
        self.busy = False

    def submit(self, fn, done):
        # fn() runs in the worker thread; done(result) in the reactor
        with self.lock:
            if self.busy:
                return False
            self.busy = True
        def work():
            try:
                res = fn()
            except Exception:
                logging.exception("sp5ui wifi: job failed")
                res = None
            with self.lock:
                self.busy = False
            self.reactor.register_async_callback(
                lambda e, r=res: done(r))
        t = threading.Thread(target=work, name='sp5ui-wifi')
        t.daemon = True
        t.start()
        return True

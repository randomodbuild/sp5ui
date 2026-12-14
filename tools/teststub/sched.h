#include <stdint.h>
struct timer { struct timer *next; uint_fast8_t (*func)(struct timer*); uint32_t waketime; };
enum { SF_DONE=0, SF_RESCHEDULE=1 };
struct task_wake { uint8_t wake; };
static inline void sched_wake_task(struct task_wake *w) { w->wake = 1; }
static inline uint8_t sched_check_wake(struct task_wake *w) { uint8_t r = w->wake; w->wake = 0; return r; }
static inline void sched_add_timer(struct timer *t) { (void)t; }
static inline void sched_del_timer(struct timer *t) { (void)t; }
#define DECL_TASK(F)
#define DECL_INIT(F)
#define DECL_SHUTDOWN(F)

#include <stdint.h>
#define DECL_CONSTANT(N, V)
#define DECL_COMMAND_FLAGS(F, FL, M)
#define HF_IN_SHUTDOWN 1
void *command_decode_ptr(uint32_t v);
#ifdef SP5UI_TEST_SENDF
void sendf_stub(const char *fmt, ...);      // provided by the test
#else
static inline void sendf_stub(const char *fmt, ...) { (void)fmt; }
#endif
#define sendf(...) sendf_stub(__VA_ARGS__)

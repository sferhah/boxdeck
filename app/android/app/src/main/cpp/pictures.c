// Counts the pictures a player decodes. libmdk asks for an answer to each one on its own thread, which Dart can't give without
// making the decoder wait for it. Used by lib/players/mdk_native.dart.
// Android and Windows (windows/CMakeLists.txt) build this same file.
#include <stdlib.h>

#ifdef _WIN32
#include <windows.h>
#define PUBLIC __declspec(dllexport)
typedef volatile LONG counter;
#define ADD_ONE(c) InterlockedIncrement(c)
#define READ(c) InterlockedCompareExchange(c, 0, 0)
#else
#include <stdatomic.h>
#define PUBLIC __attribute__((visibility("default")))
typedef atomic_int counter;
#define ADD_ONE(c) atomic_fetch_add(c, 1)
#define READ(c) atomic_load(c)
#endif

PUBLIC counter *pictures_new(void) { return calloc(1, sizeof(counter)); }
PUBLIC int pictures_count(counter *count) { return (int)READ(count); }
PUBLIC void pictures_free(counter *count) { free((void *)count); }

// mdkVideoCallback: the picture goes on untouched, and none is kept back
PUBLIC int pictures_seen(void **frame, int track, void *count) {
    (void)frame, (void)track;
    ADD_ONE((counter *)count);
    return 0;
}
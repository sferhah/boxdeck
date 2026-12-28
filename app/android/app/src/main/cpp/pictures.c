// Counts the pictures a player decodes. libmdk asks for an answer to each one on its own thread, which Dart can't give without
// making the decoder wait for it. Used by lib/players/mdk_native.dart.
#include <stdatomic.h>
#include <stdlib.h>

#define PUBLIC __attribute__((visibility("default")))

PUBLIC atomic_int *pictures_new(void) { return calloc(1, sizeof(atomic_int)); }
PUBLIC int pictures_count(atomic_int *count) { return atomic_load(count); }
PUBLIC void pictures_free(atomic_int *count) { free(count); }

// mdkVideoCallback: the picture goes on untouched, and none is kept back
PUBLIC int pictures_seen(void **frame, int track, void *count) {
    atomic_fetch_add((atomic_int *)count, 1);
    return 0;
}
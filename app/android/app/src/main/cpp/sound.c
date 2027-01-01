// Sound the device has no decoder for (Dolby, DTS), decoded for ExoPlayer by the FFmpeg that comes with fvp (libffmpeg.so). Used by Sound.kt.
// It is opened when needed, never linked: without it, or with another version of it, there is no such sound and nothing else changes.
// FFmpeg's headers aren't in fvp's package: what is used of them is declared here, as in libavcodec 63. Compare it before changing MAJOR.
#include <dlfcn.h>
#include <jni.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define MAJOR 63
#define PADDING 64  // AV_INPUT_BUFFER_PADDING_SIZE
#define S16 1       // AV_SAMPLE_FMT_S16

typedef struct {
    int order, count;
    union { uint64_t mask; void *map; } u;
    void *opaque;
} Layout;  // AVChannelLayout, whole

typedef struct {
    uint8_t *data[8];
    int linesize[8];
    uint8_t **extended_data;
    int width, height, nb_samples, format;
} Frame;  // the beginning of AVFrame, which only FFmpeg itself makes

static struct {
    unsigned (*avcodec_version)(void);
    const void *(*avcodec_find_decoder_by_name)(const char *);
    void *(*avcodec_alloc_context3)(const void *);
    int (*avcodec_open2)(void *, const void *, void **);
    int (*avcodec_send_packet)(void *, const void *);
    int (*avcodec_receive_frame)(void *, Frame *);
    void (*avcodec_flush_buffers)(void *);
    void (*avcodec_free_context)(void **);
    void *(*av_packet_alloc)(void);
    int (*av_packet_from_data)(void *, uint8_t *, int);
    void (*av_packet_unref)(void *);
    void (*av_packet_free)(void **);
    Frame *(*av_frame_alloc)(void);
    void (*av_frame_free)(Frame **);
    void *(*av_malloc)(size_t);
    void (*av_free)(void *);
    int (*av_opt_get_int)(void *, const char *, int, int64_t *);
    int (*av_opt_get_chlayout)(void *, const char *, int, Layout *);
    int (*av_channel_layout_compare)(const Layout *, const Layout *);
    void (*av_channel_layout_uninit)(Layout *);
    int (*swr_alloc_set_opts2)(void **, const Layout *, int, int, const Layout *, int, int, int, void *);
    int (*swr_init)(void *);
    int (*swr_convert)(void *, uint8_t *const *, int, const uint8_t *const *, int);
    void (*swr_free)(void **);
} ff;

static int there;
static pthread_once_t once = PTHREAD_ONCE_INIT;

static void find(void) {
    void *lib = dlopen("libffmpeg.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) return;
#define FIND(name) if (!(*(void **)&ff.name = dlsym(lib, #name))) return
    FIND(avcodec_version); FIND(avcodec_find_decoder_by_name); FIND(avcodec_alloc_context3); FIND(avcodec_open2);
    FIND(avcodec_send_packet); FIND(avcodec_receive_frame); FIND(avcodec_flush_buffers); FIND(avcodec_free_context);
    FIND(av_packet_alloc); FIND(av_packet_from_data); FIND(av_packet_unref); FIND(av_packet_free);
    FIND(av_frame_alloc); FIND(av_frame_free); FIND(av_malloc); FIND(av_free);
    FIND(av_opt_get_int); FIND(av_opt_get_chlayout); FIND(av_channel_layout_compare); FIND(av_channel_layout_uninit);
    FIND(swr_alloc_set_opts2); FIND(swr_init); FIND(swr_convert); FIND(swr_free);
    there = ff.avcodec_version() >> 16 == MAJOR;
}

typedef struct {
    void *codec, *packet, *swr;
    Frame *frame;
    Layout layout;
    int rate, format;
    uint8_t *out;
    int size, room;
} Sound;

static void close_sound(Sound *s) {
    if (s->swr) ff.swr_free(&s->swr);
    if (s->frame) ff.av_frame_free(&s->frame);
    if (s->packet) ff.av_packet_free(&s->packet);
    if (s->codec) ff.avcodec_free_context(&s->codec);
    ff.av_channel_layout_uninit(&s->layout);
    free(s->out);
    free(s);
}

// What comes out changes with the programme: stereo in the advertisements, 5.1 in the film
static int prepare(Sound *s) {
    int64_t rate = 0;
    Layout layout;
    memset(&layout, 0, sizeof layout);
    if (ff.av_opt_get_int(s->codec, "ar", 0, &rate) < 0 || rate <= 0 || ff.av_opt_get_chlayout(s->codec, "ch_layout", 0, &layout) < 0) return 0;
    if (s->swr && rate == s->rate && s->frame->format == s->format && !ff.av_channel_layout_compare(&layout, &s->layout)) {
        ff.av_channel_layout_uninit(&layout);
        return 1;
    }
    if (s->swr) ff.swr_free(&s->swr);
    ff.av_channel_layout_uninit(&s->layout);
    s->layout = layout;
    s->rate = (int)rate;
    s->format = s->frame->format;
    if (layout.count > 0 && ff.swr_alloc_set_opts2(&s->swr, &layout, S16, s->rate, &layout, s->format, s->rate, 0, NULL) >= 0 && ff.swr_init(s->swr) >= 0) return 1;
    if (s->swr) ff.swr_free(&s->swr);
    return 0;
}

static int keep(Sound *s) {
    int more = s->frame->nb_samples * s->layout.count * 2;
    if (s->size + more > s->room) {
        uint8_t *bigger = realloc(s->out, s->size + more);
        if (!bigger) return 0;
        s->out = bigger;
        s->room = s->size + more;
    }
    uint8_t *to = s->out + s->size;
    int made = ff.swr_convert(s->swr, &to, s->frame->nb_samples, (const uint8_t *const *)s->frame->extended_data, s->frame->nb_samples);
    if (made < 0) return 0;
    s->size += made * s->layout.count * 2;
    return 1;
}

#define NATIVE(type, name) JNIEXPORT type JNICALL Java_io_github_sferhah_boxdeck_tv_Ffmpeg_##name

NATIVE(jboolean, has)(JNIEnv *env, jobject self, jstring name) {
    (void)self;
    pthread_once(&once, find);
    if (!there) return JNI_FALSE;
    const char *n = (*env)->GetStringUTFChars(env, name, NULL);
    if (!n) return JNI_FALSE;
    int found = ff.avcodec_find_decoder_by_name(n) != NULL;
    (*env)->ReleaseStringUTFChars(env, name, n);
    return found ? JNI_TRUE : JNI_FALSE;
}

// 0: it can't. Asked only after has().
NATIVE(jlong, open)(JNIEnv *env, jobject self, jstring name) {
    (void)self;
    const char *n = (*env)->GetStringUTFChars(env, name, NULL);
    if (!n) return 0;
    const void *decoder = ff.avcodec_find_decoder_by_name(n);
    (*env)->ReleaseStringUTFChars(env, name, n);
    Sound *s = decoder ? calloc(1, sizeof(Sound)) : NULL;
    if (!s) return 0;
    s->codec = ff.avcodec_alloc_context3(decoder);
    s->packet = ff.av_packet_alloc();
    s->frame = ff.av_frame_alloc();
    if (s->codec && s->packet && s->frame && ff.avcodec_open2(s->codec, decoder, NULL) >= 0) return (jlong)(intptr_t)s;
    close_sound(s);
    return 0;
}

// How many bytes came out, for take(): none when the packet is damaged, or when more is needed first. -1: no memory.
NATIVE(jint, decode)(JNIEnv *env, jobject self, jlong sound, jobject data, jint size) {
    (void)self;
    Sound *s = (Sound *)(intptr_t)sound;
    s->size = 0;
    const uint8_t *in = (*env)->GetDirectBufferAddress(env, data);
    if (!in || size <= 0 || size > (*env)->GetDirectBufferCapacity(env, data)) return 0;
    uint8_t *copy = ff.av_malloc((size_t)size + PADDING);
    if (!copy) return -1;
    memcpy(copy, in, size);
    memset(copy + size, 0, PADDING);
    if (ff.av_packet_from_data(s->packet, copy, size) < 0) {
        ff.av_free(copy);
        return -1;
    }
    int sent = ff.avcodec_send_packet(s->codec, s->packet);
    ff.av_packet_unref(s->packet);
    if (sent < 0) return 0;
    int rate = 0;
    Layout first;
    while (ff.avcodec_receive_frame(s->codec, s->frame) >= 0) {
        if (!prepare(s)) continue;
        // one answer holds one kind of sound only
        if (s->size && (rate != s->rate || first.count != s->layout.count)) s->size = 0;
        rate = s->rate;
        first = s->layout;
        if (!keep(s)) return -1;
    }
    return s->size;
}

NATIVE(void, take)(JNIEnv *env, jobject self, jlong sound, jobject to) {
    (void)self;
    Sound *s = (Sound *)(intptr_t)sound;
    uint8_t *out = (*env)->GetDirectBufferAddress(env, to);
    if (out && s->size <= (*env)->GetDirectBufferCapacity(env, to)) memcpy(out, s->out, s->size);
}

NATIVE(jint, rate)(JNIEnv *env, jobject self, jlong sound) {
    (void)env, (void)self;
    return ((Sound *)(intptr_t)sound)->rate;
}

NATIVE(jint, channels)(JNIEnv *env, jobject self, jlong sound) {
    (void)env, (void)self;
    return ((Sound *)(intptr_t)sound)->layout.count;
}

NATIVE(void, flush)(JNIEnv *env, jobject self, jlong sound) {
    (void)env, (void)self;
    ff.avcodec_flush_buffers(((Sound *)(intptr_t)sound)->codec);
}

NATIVE(void, close)(JNIEnv *env, jobject self, jlong sound) {
    (void)env, (void)self;
    close_sound((Sound *)(intptr_t)sound);
}

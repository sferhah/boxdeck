#import "VlcCore.h"

#import <stdatomic.h>
#import <vlc/vlc.h>

@implementation VlcState
@end

@interface VlcCore () {
 @public
  libvlc_media_player_t *_player;
  CVPixelBufferPoolRef _pool;
  atomic_long _pictures;
  atomic_bool _closed;
  dispatch_queue_t _hands;
  void (^_show)(CVPixelBufferRef);
  NSInteger _width, _height;
  VlcState *_last;
  BOOL _looking;
}
@end

static libvlc_instance_t *library(void) {
  static libvlc_instance_t *made;
  static dispatch_once_t once;
  dispatch_once(&once, ^{
    const char *const args[] = {"--no-spu", "--no-sub-autodetect-file", "--no-video-title-show", "--no-stats"};
    made = libvlc_new(sizeof args / sizeof *args, args);
  });
  return made;
}

// ---- the library's own threads

/// What the stream says of its first picture track.
static BOOL described(libvlc_media_player_t *player, uint32_t *codec, libvlc_video_track_t *video) {
  libvlc_media_t *media = libvlc_media_player_get_media(player);
  if (!media) return NO;
  libvlc_media_track_t **tracks;
  unsigned n = libvlc_media_tracks_get(media, &tracks);
  BOOL found = NO;
  for (unsigned i = 0; i < n && !found; i++) {
    if (tracks[i]->i_type != libvlc_track_video) continue;
    *codec = tracks[i]->i_codec;
    *video = *tracks[i]->video;
    found = YES;
  }
  if (n) libvlc_media_tracks_release(tracks, n);
  libvlc_media_release(media);
  return found;
}

static unsigned setup(void **opaque, char *chroma, unsigned *width, unsigned *height, unsigned *pitches, unsigned *lines) {
  VlcCore *core = (__bridge VlcCore *)*opaque;
  // it gives the decoder's own size, with lines that are no picture (1090 for 1080), and makes the picture that large if asked to
  uint32_t codec;
  libvlc_video_track_t video;
  for (int i = 0; i <= 30; i++) {  // the stream's own may be known a little later
    if (described(core->_player, &codec, &video) && video.i_width && video.i_height) {
      if (core.log) core.log([NSString stringWithFormat:@"%ux%u of %ux%u, known after %d ms", video.i_width, video.i_height, *width, *height, i * 10]);
      if (video.i_width <= *width && video.i_height <= *height) *width = video.i_width, *height = video.i_height;
      break;
    }
    if (i == 30 && core.log) core.log([NSString stringWithFormat:@"%ux%u, its own size isn't known yet", *width, *height]);
    usleep(10000);
  }
  // blue, green and red, so that the library turns the colours: Flutter takes every picture's for those of the old standard
  memcpy(chroma, "BGRA", 4);
  NSDictionary *want = @{
    (id)kCVPixelBufferPixelFormatTypeKey : @(kCVPixelFormatType_32BGRA),
    (id)kCVPixelBufferWidthKey : @(*width),
    (id)kCVPixelBufferHeightKey : @(*height),
    (id)kCVPixelBufferMetalCompatibilityKey : @YES,
    (id)kCVPixelBufferIOSurfacePropertiesKey : @{},
  };
  CVPixelBufferPoolRef pool = NULL;
  CVPixelBufferRef one = NULL;
  if (CVPixelBufferPoolCreate(NULL, NULL, (__bridge CFDictionaryRef)want, &pool) || CVPixelBufferPoolCreatePixelBuffer(NULL, pool, &one)) return 0;
  *pitches = (unsigned)CVPixelBufferGetBytesPerRow(one);
  *lines = *height;
  CVPixelBufferRelease(one);
  @synchronized(core) {
    if (core->_pool) CVPixelBufferPoolRelease(core->_pool);
    core->_pool = pool;
    core->_width = *width;
    core->_height = *height;
  }
  return 1;
}

static void *take(void *opaque, void **planes) {
  VlcCore *core = (__bridge VlcCore *)opaque;
  CVPixelBufferRef buffer = NULL;
  @synchronized(core) {
    if (core->_pool) CVPixelBufferPoolCreatePixelBuffer(NULL, core->_pool, &buffer);
  }
  if (!buffer) abort();  // no memory for a picture: nothing can go on
  CVPixelBufferLockBaseAddress(buffer, 0);
  *planes = CVPixelBufferGetBaseAddress(buffer);
  return buffer;
}

static void written(void *opaque, void *picture, void *const *planes) { CVPixelBufferUnlockBaseAddress(picture, 0); }

static void display(void *opaque, void *picture) {
  VlcCore *core = (__bridge VlcCore *)opaque;
  atomic_fetch_add(&core->_pictures, 1);
  if (!atomic_load(&core->_closed)) core->_show(picture);
  CVPixelBufferRelease(picture);
}

@implementation VlcCore

- (instancetype)initWithShow:(void (^)(CVPixelBufferRef))show {
  if ((self = [super init])) {
    _show = [show copy];
    _hands = dispatch_queue_create("boxdeck.vlc", DISPATCH_QUEUE_SERIAL);
    _last = [VlcState new];
  }
  return self;
}

- (void)play:(NSString *)url from:(NSInteger)ms onProcessor:(BOOL)onProcessor volume:(int)volume {
  dispatch_async(_hands, ^{
    libvlc_instance_t *vlc = library();
    libvlc_media_t *media = vlc ? libvlc_media_new_location(vlc, url.UTF8String) : NULL;
    if (!media) {
      if (self.log) self.log(@"the library can't be started");
      self->_last.ended = YES;
      return;
    }
    libvlc_media_add_option(media, ":network-caching=800");
    if (onProcessor) libvlc_media_add_option(media, ":avcodec-hw=none"), libvlc_media_add_option(media, ":codec=avcodec,none");
    if (ms > 0) libvlc_media_add_option(media, [NSString stringWithFormat:@":start-time=%.3f", ms / 1000.0].UTF8String);
    self->_player = libvlc_media_player_new_from_media(media);
    libvlc_media_release(media);
    libvlc_video_set_callbacks(self->_player, take, written, display, (__bridge void *)self);
    libvlc_video_set_format_callbacks(self->_player, setup, NULL);
    libvlc_media_player_play(self->_player);
    libvlc_audio_set_volume(self->_player, volume);
  });
}

- (void)ask:(void (^)(libvlc_media_player_t *))what {
  dispatch_async(_hands, ^{
    if (self->_player) what(self->_player);
  });
}

- (void)held:(BOOL)on {
  [self ask:^(libvlc_media_player_t *p) { libvlc_media_player_set_pause(p, on); }];
}

- (void)volume:(int)volume {
  [self ask:^(libvlc_media_player_t *p) { libvlc_audio_set_volume(p, volume); }];
}

- (void)seek:(NSInteger)ms done:(void (^)(void))done {
  dispatch_async(_hands, ^{
    if (self->_player) libvlc_media_player_set_time(self->_player, ms);
    done();
  });
}

- (VlcState *)look {
  // what it said the last time; the next answer is asked for meanwhile, so that nobody waits for the library
  @synchronized(self) {
    if (!_looking) {
      _looking = YES;
      dispatch_async(_hands, ^{
        VlcState *now = [self read];
        @synchronized(self) {
          self->_last = now;
          self->_looking = NO;
        }
      });
    }
    return _last;
  }
}

- (VlcState *)read {
  VlcState *s = [VlcState new];
  s.pixel = 1;
  libvlc_media_player_t *p = _player;
  if (!p) {
    s.ended = _last.ended;
    return s;
  }
  libvlc_state_t state = libvlc_media_player_get_state(p);
  s.ended = state == libvlc_Ended || state == libvlc_Error;
  if (state == libvlc_Error && self.log) self.log(@"error");
  s.time = MAX(0, libvlc_media_player_get_time(p));
  s.length = MAX(0, libvlc_media_player_get_length(p));
  s.pictures = atomic_load(&_pictures);
  @synchronized(self) {
    s.width = _width;
    s.height = _height;
  }
  uint32_t codec;
  libvlc_video_track_t video;
  if (described(p, &codec, &video)) {
    s.kind = [[NSString alloc] initWithBytes:&codec length:4 encoding:NSISOLatin1StringEncoding];
    // the library fills what it was given with the picture, whatever its size: shown as the stream says, it has its own shape again
    if (video.i_width && video.i_height && s.width) s.width = video.i_width, s.height = video.i_height;
    if (video.i_sar_num && video.i_sar_den) s.pixel = (double)video.i_sar_num / video.i_sar_den;
    if (video.i_frame_rate_den) s.rate = (double)video.i_frame_rate_num / video.i_frame_rate_den;
  }
  return s;
}

- (void)close {
  if (atomic_exchange(&_closed, true)) return;
  self.log = nil;
  dispatch_async(_hands, ^{  // holds this object until the library has let go of it
    libvlc_media_player_t *p = self->_player;
    self->_player = NULL;
    if (!p) return;
    libvlc_media_player_stop(p);
    libvlc_media_player_release(p);
    @synchronized(self) {
      if (self->_pool) CVPixelBufferPoolRelease(self->_pool);
      self->_pool = NULL;
    }
  });
}

@end

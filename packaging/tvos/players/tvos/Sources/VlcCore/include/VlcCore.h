#import <CoreVideo/CoreVideo.h>
#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// How a stream is doing.
@interface VlcState : NSObject
@property(nonatomic) int64_t time, length;
@property(nonatomic) NSInteger pictures, width, height;
@property(nonatomic) double pixel, rate;
@property(nonatomic) BOOL ended;
@property(nonatomic, nullable) NSString *kind;
@end

/// One stream in libVLC, whose pictures come as buffers; what is asked is done on a thread of its own.
@interface VlcCore : NSObject
@property(atomic, copy, nullable) void (^log)(NSString *);
- (instancetype)initWithShow:(void (^)(CVPixelBufferRef))show;
- (void)play:(NSString *)url from:(NSInteger)ms onProcessor:(BOOL)onProcessor volume:(int)volume;
- (void)held:(BOOL)on;
- (void)volume:(int)volume;
- (void)seek:(NSInteger)ms done:(void (^)(void))done;
- (VlcState *)look;
/// Nothing more is shown, at once; the library stops when it can.
- (void)close;
@end

NS_ASSUME_NONNULL_END

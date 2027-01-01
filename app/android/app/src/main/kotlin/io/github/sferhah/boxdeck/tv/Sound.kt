package io.github.sferhah.boxdeck.tv

import android.os.Handler
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.MimeTypes
import androidx.media3.common.util.UnstableApi
import androidx.media3.common.util.Util
import androidx.media3.decoder.CryptoConfig
import androidx.media3.decoder.DecoderException
import androidx.media3.decoder.DecoderInputBuffer
import androidx.media3.decoder.SimpleDecoder
import androidx.media3.decoder.SimpleDecoderOutputBuffer
import androidx.media3.exoplayer.audio.AudioRendererEventListener
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DecoderAudioRenderer
import java.nio.ByteBuffer

/** The FFmpeg that comes with fvp, by src/main/cpp/sound.c. */
internal object Ffmpeg {
    private val loaded = try {
        System.loadLibrary("sound")
        true
    } catch (e: UnsatisfiedLinkError) {
        false
    }

    /** Its decoder for a kind of sound, or null. */
    fun decoder(mime: String?): String? = when (mime) {
        MimeTypes.AUDIO_AC3 -> "ac3"
        MimeTypes.AUDIO_E_AC3, MimeTypes.AUDIO_E_AC3_JOC -> "eac3"
        MimeTypes.AUDIO_DTS, MimeTypes.AUDIO_DTS_HD, MimeTypes.AUDIO_DTS_EXPRESS -> "dca"
        MimeTypes.AUDIO_TRUEHD -> "truehd"
        MimeTypes.AUDIO_MPEG_L1 -> "mp1"
        MimeTypes.AUDIO_MPEG_L2 -> "mp2"
        else -> null
    }?.takeIf { loaded && has(it) }

    private external fun has(name: String): Boolean
    external fun open(name: String): Long
    external fun decode(sound: Long, data: ByteBuffer, size: Int): Int
    external fun take(sound: Long, to: ByteBuffer)
    external fun rate(sound: Long): Int
    external fun channels(sound: Long): Int
    external fun flush(sound: Long)
    external fun close(sound: Long)
}

/** Plays what the device itself can't: it comes after the device's own in the list, and is only asked then. */
@OptIn(UnstableApi::class)
internal class FfmpegSound(handler: Handler, listener: AudioRendererEventListener, sink: AudioSink) : DecoderAudioRenderer<FfmpegDecoder>(handler, listener, sink) {
    override fun getName() = "FfmpegSound"

    override fun supportsFormatInternal(format: Format) = when {
        Ffmpeg.decoder(format.sampleMimeType) == null -> C.FORMAT_UNSUPPORTED_SUBTYPE
        format.cryptoType != C.CRYPTO_TYPE_NONE -> C.FORMAT_UNSUPPORTED_DRM
        else -> C.FORMAT_HANDLED
    }

    override fun createDecoder(format: Format, cryptoConfig: CryptoConfig?) = FfmpegDecoder(Ffmpeg.decoder(format.sampleMimeType)!!)

    override fun getOutputFormat(decoder: FfmpegDecoder): Format = Util.getPcmFormat(C.ENCODING_PCM_16BIT, decoder.channels, decoder.rate)
}

/** Empty: SimpleDecoder fills them by itself. */
@Suppress("UNCHECKED_CAST")
private inline fun <reified T> places() = arrayOfNulls<T>(16) as Array<T>

@OptIn(UnstableApi::class)
internal class FfmpegDecoder(private val codec: String) :
    SimpleDecoder<DecoderInputBuffer, SimpleDecoderOutputBuffer, DecoderException>(places<DecoderInputBuffer>(), places<SimpleDecoderOutputBuffer>()) {
    private val sound = Ffmpeg.open(codec)

    @Volatile var rate = 0
        private set

    @Volatile var channels = 0
        private set

    init {
        if (sound == 0L) throw DecoderException("FFmpeg can't open $codec")
        setInitialInputBufferSize(8192)
    }

    override fun getName() = "ffmpeg $codec"
    override fun createInputBuffer() = DecoderInputBuffer(DecoderInputBuffer.BUFFER_REPLACEMENT_MODE_DIRECT)
    override fun createOutputBuffer() = SimpleDecoderOutputBuffer(::releaseOutputBuffer)
    override fun createUnexpectedDecodeException(error: Throwable) = DecoderException("FFmpeg, $codec", error)

    override fun decode(input: DecoderInputBuffer, output: SimpleDecoderOutputBuffer, reset: Boolean): DecoderException? {
        if (reset) Ffmpeg.flush(sound)
        val data = input.data!!
        val size = Ffmpeg.decode(sound, data, data.limit())
        if (size < 0) return DecoderException("FFmpeg, $codec: no memory")
        // a damaged packet, as broadcasts have: the sound goes on with the next one
        if (size == 0) {
            output.shouldBeSkipped = true
            return null
        }
        rate = Ffmpeg.rate(sound)
        channels = Ffmpeg.channels(sound)
        val to = output.init(input.timeUs, size)
        Ffmpeg.take(sound, to)
        to.position(0).limit(size)
        return null
    }

    override fun release() {
        super.release() // waits for its thread
        Ffmpeg.close(sound)
    }
}

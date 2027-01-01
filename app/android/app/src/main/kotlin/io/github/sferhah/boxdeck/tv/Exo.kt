package io.github.sferhah.boxdeck.tv

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.Surface
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import androidx.media3.common.Tracks
import androidx.media3.common.VideoSize
import androidx.media3.common.util.ParsableByteArray
import androidx.media3.common.util.TimestampAdjuster
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.DecoderReuseEvaluation
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.Renderer
import androidx.media3.exoplayer.analytics.AnalyticsListener
import androidx.media3.exoplayer.audio.AudioRendererEventListener
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.hls.DefaultHlsExtractorFactory
import androidx.media3.exoplayer.hls.HlsMediaSource
import androidx.media3.exoplayer.mediacodec.MediaCodecSelector
import androidx.media3.exoplayer.source.LoadEventInfo
import androidx.media3.exoplayer.source.MediaLoadData
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.extractor.DefaultExtractorsFactory
import androidx.media3.extractor.Extractor
import androidx.media3.extractor.ExtractorOutput
import androidx.media3.extractor.ExtractorsFactory
import androidx.media3.extractor.text.SubtitleParser
import androidx.media3.extractor.ts.AdtsReader
import androidx.media3.extractor.ts.DefaultTsPayloadReaderFactory
import androidx.media3.extractor.ts.ElementaryStreamReader
import androidx.media3.extractor.ts.MpegAudioReader
import androidx.media3.extractor.ts.PesReader
import androidx.media3.extractor.ts.TsExtractor
import androidx.media3.extractor.ts.TsPayloadReader
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.view.TextureRegistry
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap

/** ExoPlayer (AndroidX Media3), for lib/players/exo_engine.dart. Each of its engines has a number and a player of its own. */
class ExoPlayers(private val context: Context, messenger: BinaryMessenger, private val textures: TextureRegistry) : MethodChannel.MethodCallHandler {
    private val channel = MethodChannel(messenger, "boxdeck/exo").also { it.setMethodCallHandler(this) }
    private val all = mutableMapOf<Int, Exo>()

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        val id = call.argument<Int>("id")!!
        val exo = all.getOrPut(id) { Exo(context, textures) { what, turn, value -> channel.invokeMethod(what, listOf(id, turn, value)) } }
        when (call.method) {
            "open" -> return result.success(
                exo.open(
                    call.argument<Int>("turn")!!, call.argument<String>("url")!!, call.argument<Number>("from")!!.toLong(),
                    call.argument<Double>("volume")!!.toFloat(),
                    call.argument<List<String>>("processor")!!.toSet(), call.argument<Boolean>("fresh")!!,
                )
            )
            "seek" -> return exo.seek(call.argument<Number>("ms")!!.toLong()) { result.success(null) }
            "stop" -> exo.stop()
            "held" -> exo.held(call.argument<Boolean>("on")!!)
            "volume" -> exo.volume(call.argument<Double>("volume")!!.toFloat())
            "close" -> all.remove(id)!!.close()
            else -> return result.notImplemented()
        }
        result.success(null)
    }

    fun close() {
        channel.setMethodCallHandler(null)
        all.values.forEach { it.close() }
        all.clear()
    }
}

/** [tell]: what happened, in which turn (the number that came with [open]), and its value. */
@OptIn(UnstableApi::class)
private class Exo(private val context: Context, private val textures: TextureRegistry, private val tell: (String, Int, Any?) -> Unit) :
    AnalyticsListener, TextureRegistry.SurfaceProducer.Callback {
    private val main = Handler(Looper.getMainLooper())
    private var player: ExoPlayer? = null
    private var texture: TextureRegistry.SurfaceProducer? = null

    /** In place of [texture], for a decoder on the processor: it makes its pictures wider than they are (720 in 768), and Flutter shows [texture]
     *  whole, with a strip of rubbish at the side. Here Android cuts it off; not used for a chip, since Flutter copies each picture. */
    private var cut: Pair<TextureRegistry.SurfaceTextureEntry, Surface>? = null
    private val onProcessor: MutableSet<String> = ConcurrentHashMap.newKeySet()
    private var turn = 0
    private var url = ""
    private var sought: (() -> Unit)? = null

    /** The kinds of picture the processor makes here, and not the device's chip. */
    private var processor = emptySet<String>()

    private fun log(text: String) = tell("log", turn, text)

    /** [fresh]: the player before is stuck, and its surface with it. Returns the texture's number. */
    fun open(turn: Int, url: String, from: Long, volume: Float, processor: Set<String>, fresh: Boolean): Long {
        if (fresh) close()
        this.turn = turn
        this.url = url
        this.processor = processor
        val p = player ?: create().also { player = it }
        // the app itself decides when a silent stream is lost, and why: the player waits longer, and doesn't ask a second time by itself
        val source = DefaultHttpDataSource.Factory().setConnectTimeoutMs(PATIENCE).setReadTimeoutMs(PATIENCE)
        val item = MediaItem.fromUri(url)
        // broadcasts often have no whole picture of the kind (IDR) a file would have
        val broadcast = DefaultTsPayloadReaderFactory.FLAG_ALLOW_NON_IDR_KEYFRAMES or DefaultTsPayloadReaderFactory.FLAG_DETECT_ACCESS_UNITS
        p.setMediaSource(
            if (Uri.parse(url).path.orEmpty().endsWith(".m3u8")) HlsMediaSource.Factory(source)
                .setExtractorFactory(DefaultHlsExtractorFactory(broadcast, true)).createMediaSource(item)
            else ProgressiveMediaSource.Factory(source, readers(broadcast))
                .setLoadErrorHandlingPolicy(DefaultLoadErrorHandlingPolicy(0)).createMediaSource(item),
            if (from > 0) from else C.TIME_UNSET,
        )
        p.volume = volume
        p.playWhenReady = true
        p.prepare()
        main.removeCallbacks(tick)
        main.post(tick)
        return cut?.first?.id() ?: texture!!.id()
    }

    /** Media3's own, with [Timed] for a broadcast's sound. */
    private fun readers(broadcast: Int): ExtractorsFactory {
        val usual = DefaultExtractorsFactory().setTsExtractorFlags(broadcast).setConstantBitrateSeekingEnabled(true)
        val inside = DefaultTsPayloadReaderFactory(broadcast)
        val streams = object : TsPayloadReader.Factory {
            override fun createInitialPayloadReaders() = inside.createInitialPayloadReaders()
            override fun createPayloadReader(streamType: Int, esInfo: TsPayloadReader.EsInfo): TsPayloadReader? = when (streamType) {
                TsExtractor.TS_STREAM_TYPE_AAC_ADTS -> PesReader(Timed(AdtsReader(false, esInfo.language, esInfo.roleFlags, MimeTypes.VIDEO_MP2T)))
                TsExtractor.TS_STREAM_TYPE_MPA, TsExtractor.TS_STREAM_TYPE_MPA_LSF -> PesReader(Timed(MpegAudioReader(esInfo.language, esInfo.roleFlags, MimeTypes.VIDEO_MP2T)))
                else -> inside.createPayloadReader(streamType, esInfo)
            }
        }
        fun ours(e: Extractor) = if (e !is TsExtractor) e else TsExtractor(
            TsExtractor.MODE_SINGLE_PMT, 0, SubtitleParser.Factory.UNSUPPORTED, TimestampAdjuster(0), streams, TsExtractor.DEFAULT_TIMESTAMP_SEARCH_BYTES,
        )
        return object : ExtractorsFactory {
            override fun createExtractors() = usual.createExtractors().map(::ours).toTypedArray()
            override fun createExtractors(uri: Uri, responseHeaders: Map<String, List<String>>) = usual.createExtractors(uri, responseHeaders).map(::ours).toTypedArray()
        }
    }

    private fun create(): ExoPlayer {
        val decoders = MediaCodecSelector { mime, secure, tunneling ->
            val found = MediaCodecSelector.DEFAULT.getDecoderInfos(mime, secure, tunneling)
            found.forEach { if (it.softwareOnly) onProcessor.add(it.name) }
            if (mime in processor) found.sortedBy { !it.softwareOnly } else found
        }
        val renderers = object : DefaultRenderersFactory(context) {
            override fun buildAudioRenderers(
                context: Context, extensionRendererMode: Int, mediaCodecSelector: MediaCodecSelector, enableDecoderFallback: Boolean,
                audioSink: AudioSink, eventHandler: Handler, eventListener: AudioRendererEventListener, out: ArrayList<Renderer>,
            ) {
                super.buildAudioRenderers(context, extensionRendererMode, mediaCodecSelector, enableDecoderFallback, audioSink, eventHandler, eventListener, out)
                out.add(FfmpegSound(eventHandler, eventListener, audioSink))
            }
        }
        val t = textures.createSurfaceProducer().also { texture = it }
        return ExoPlayer.Builder(context, renderers.setEnableDecoderFallback(true).setMediaCodecSelector(decoders))
            // as the other players: half a second before it starts, 8 s at most
            .setLoadControl(DefaultLoadControl.Builder().setBufferDurationsMs(8000, 8000, 500, 500).setPrioritizeTimeOverSizeThresholds(true).build())
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build(), false)
            .build().apply {
                trackSelectionParameters = trackSelectionParameters.buildUpon().setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true).build()
                addAnalyticsListener(this@Exo)
                t.setCallback(this@Exo)
                setVideoSurface(t.surface)
            }
    }

    fun stop() {
        main.removeCallbacks(tick)
        url = ""
        player?.stop()
        player?.clearMediaItems()
        arrived()
    }

    fun close() {
        stop()
        player?.release()
        texture?.release()
        cut?.run { second.release(); first.release() }
        cut = null
        player = null
        texture = null
    }

    fun held(on: Boolean) {
        player?.playWhenReady = !on
    }

    fun volume(value: Float) {
        player?.volume = value
    }

    /** [done]: once it is there. */
    fun seek(ms: Long, done: () -> Unit) {
        arrived()
        val p = player
        if (p == null || p.playbackState == Player.STATE_IDLE) return done()
        sought = done
        p.seekTo(ms)
        if (p.playbackState == Player.STATE_READY) arrived()
    }

    private fun arrived() {
        val done = sought
        sought = null
        done?.invoke()
    }

    // Android takes the surface away in the background
    override fun onSurfaceAvailable() {
        if (cut == null) player?.setVideoSurface(texture?.surface)
    }

    override fun onSurfaceCleanup() {
        if (cut == null) player?.setVideoSurface(null)
    }

    private val period = Timeline.Period()

    /** Where it is, several times a second: the app can't wait for an answer each time it wants to know. */
    private val tick = object : Runnable {
        override fun run() {
            val p = player ?: return
            var at = p.currentPosition
            // a live playlist's beginning moves on, and the place in it goes back: counted from where it was opened
            if (p.isCurrentMediaItemDynamic && !p.currentTimeline.isEmpty) at -= p.currentTimeline.getPeriod(p.currentPeriodIndex, period).positionInWindowMs
            val made = if (p.videoFormat == null) null else p.videoDecoderCounters?.run {
                ensureUpdated()
                renderedOutputBufferCount + skippedOutputBufferCount + droppedBufferCount
            }
            val rate = p.videoFormat?.frameRate?.takeIf { it > 0 } ?: 0f
            tell("at", turn, listOf(at, p.totalBufferedDuration, p.duration.takeIf { it != C.TIME_UNSET } ?: 0L, made, rate.toDouble()))
            main.postDelayed(this, 200)
        }
    }

    override fun onPlaybackStateChanged(eventTime: AnalyticsListener.EventTime, state: Int) {
        log(when (state) { Player.STATE_IDLE -> "idle"; Player.STATE_BUFFERING -> "waits for more"; Player.STATE_READY -> "ready"; else -> "ended" })
        if (state != Player.STATE_BUFFERING) arrived()
        if (state == Player.STATE_ENDED) tell("end", turn, null)
    }

    override fun onPlayerError(eventTime: AnalyticsListener.EventTime, error: PlaybackException) {
        log("error ${error.errorCodeName}: ${error.cause}")
        tell("end", turn, null)
    }

    /** All of it is read: of a live channel, that is the end. A playlist's pieces end too, but have addresses of their own. */
    override fun onLoadCompleted(eventTime: AnalyticsListener.EventTime, loadEventInfo: LoadEventInfo, mediaLoadData: MediaLoadData) {
        if (mediaLoadData.dataType == C.DATA_TYPE_MEDIA && loadEventInfo.dataSpec.uri.toString() == url) tell("read", turn, null)
    }

    override fun onLoadError(eventTime: AnalyticsListener.EventTime, loadEventInfo: LoadEventInfo, mediaLoadData: MediaLoadData, error: IOException, wasCanceled: Boolean) {
        if (!wasCanceled) log("could not read: $error")
    }

    override fun onVideoSizeChanged(eventTime: AnalyticsListener.EventTime, videoSize: VideoSize) {
        tell("size", turn, listOf(videoSize.width * videoSize.pixelWidthHeightRatio.toDouble(), videoSize.height.toDouble()))
    }

    override fun onTracksChanged(eventTime: AnalyticsListener.EventTime, tracks: Tracks) {
        for (g in tracks.groups) for (i in 0 until g.length) {
            if (g.type == C.TRACK_TYPE_VIDEO || g.type == C.TRACK_TYPE_AUDIO) {
                log("${if (g.isTrackSelected(i)) "plays" else if (g.isTrackSupported(i)) "has" else "can't play"} ${Format.toLogString(g.getTrackFormat(i))}")
            }
        }
    }

    override fun onVideoInputFormatChanged(eventTime: AnalyticsListener.EventTime, format: Format, decoderReuseEvaluation: DecoderReuseEvaluation?) {
        tell("kind", turn, format.sampleMimeType)
    }

    override fun onVideoDecoderInitialized(eventTime: AnalyticsListener.EventTime, decoderName: String, initializedTimestampMs: Long, initializationDurationMs: Long) {
        log("video decoder $decoderName, $initializationDurationMs ms")
        if (decoderName !in onProcessor || cut != null) return
        val entry = textures.createSurfaceTexture()
        val surface = Surface(entry.surfaceTexture())
        cut = entry to surface
        player?.setVideoSurface(surface)
        tell("texture", turn, entry.id())
    }

    override fun onAudioDecoderInitialized(eventTime: AnalyticsListener.EventTime, decoderName: String, initializedTimestampMs: Long, initializationDurationMs: Long) =
        log("audio decoder $decoderName, $initializationDurationMs ms")

    override fun onVideoCodecError(eventTime: AnalyticsListener.EventTime, videoCodecError: Exception) = log("video decoder: $videoCodecError")
    override fun onAudioCodecError(eventTime: AnalyticsListener.EventTime, audioCodecError: Exception) = log("audio decoder: $audioCodecError")
    override fun onAudioSinkError(eventTime: AnalyticsListener.EventTime, audioSinkError: Exception) = log("sound: $audioSinkError")
    override fun onAudioUnderrun(eventTime: AnalyticsListener.EventTime, bufferSize: Int, bufferSizeMs: Long, elapsedSinceLastFeedMs: Long) = log("sound ran dry")
    override fun onDroppedVideoFrames(eventTime: AnalyticsListener.EventTime, droppedFrames: Int, elapsedMs: Long) = log("$droppedFrames pictures left out in $elapsedMs ms")

    private companion object {
        const val PATIENCE = 60_000
    }
}

/** Sound whose first packets don't say when they are to be heard, as a receiver's converted streams begin: Media3 gives up the whole stream at the
 *  first one. They are left out; later on, the sound goes on from the packet before. */
@OptIn(UnstableApi::class)
private class Timed(private val reader: ElementaryStreamReader) : ElementaryStreamReader {
    private var timed = false

    override fun seek() {
        timed = false
        reader.seek()
    }

    override fun createTracks(extractorOutput: ExtractorOutput, idGenerator: TsPayloadReader.TrackIdGenerator) = reader.createTracks(extractorOutput, idGenerator)

    override fun packetStarted(pesTimeUs: Long, flags: Int) {
        if (pesTimeUs == C.TIME_UNSET) return
        timed = true
        reader.packetStarted(pesTimeUs, flags)
    }

    override fun consume(data: ParsableByteArray) = if (timed) reader.consume(data) else data.skipBytes(data.bytesLeft())

    override fun packetFinished(isEndOfInput: Boolean) {
        if (timed) reader.packetFinished(isEndOfInput)
    }
}

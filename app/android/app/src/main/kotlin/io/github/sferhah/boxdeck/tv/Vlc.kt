package io.github.sferhah.boxdeck.tv

import android.content.Context
import android.graphics.SurfaceTexture
import android.net.Uri
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.view.Surface
import io.flutter.view.TextureRegistry
import org.videolan.libvlc.LibVLC
import org.videolan.libvlc.Media
import org.videolan.libvlc.MediaPlayer

/** VLC (libVLC 3), for lib/players/vlc_engine.dart. The library is asked on a thread of its own: it can take long to stop, or never come back. */
class Vlc(private val context: Context, private val textures: TextureRegistry, private val tell: Tell) : AndroidPlayer {
    private val main = Handler(Looper.getMainLooper())
    private var core: Core? = null
    private var turn = 0
    private var volume = 1f

    override fun open(turn: Int, url: String, from: Long, volume: Float, processor: Set<String>, fresh: Boolean): Long {
        if (fresh) close()
        this.turn = turn
        this.volume = volume
        val before = core ?: Core().also { core = it }
        before.play(turn, url, from, processor)
        main.postDelayed({
            // still stopping the stream before: the new one doesn't wait for it
            if (turn == this.turn && core === before && before.begun != turn) {
                tell("log", turn, "does not stop, left behind")
                before.close()
                val next = Core().also { core = it }
                tell("texture", turn, next.texture.id())
                next.play(turn, url, from, processor)
            }
        }, PATIENCE)
        return before.texture.id()
    }

    override fun stop() {
        turn = 0
        core?.stop()
    }

    override fun close() {
        turn = 0
        core?.close()
        core = null
    }

    override fun held(on: Boolean) {
        core?.held(on)
    }

    override fun volume(value: Float) {
        volume = value
        core?.run { ask { loud() } }
    }

    override fun seek(ms: Long, done: () -> Unit) {
        val c = core ?: return done()
        c.ask {
            if (c.media != null) c.player.setTime(ms, false)
            main.post(done)
        }
    }

    /** One player with its thread and its surface. All but [texture] and what is marked belongs to the thread. */
    private inner class Core : TextureRegistry.SurfaceProducer.Callback {
        private val thread = HandlerThread("vlc").apply { start() }
        private val hands = Handler(thread.looper)
        val texture: TextureRegistry.SurfaceProducer = textures.createSurfaceProducer().also {
            it.setSize(WIDTH, HEIGHT)
            it.setCallback(this)
        }
        private val nowhere = Surface(SurfaceTexture(0))
        lateinit var player: MediaPlayer
            private set
        var media: Media? = null
            private set

        /** The turn of what it plays, or last did. Read by the main thread. */
        @Volatile
        var begun = 0
            private set
        private var held = false
        private var first = -1L
        private var size = ""
        private var slow = false
        private var kind: String? = null

        init {
            val surface = texture.surface
            ask {
                player = MediaPlayer(library(context))
                show(surface)
            }
        }

        fun ask(what: () -> Unit) {
            hands.post(what)
        }

        private fun say(turn: Int, what: String, value: Any?) = main.post { if (turn == this@Vlc.turn) tell(what, turn, value) }

        private fun show(surface: Surface) {
            val out = player.vlcVout
            if (out.areViewsAttached()) out.detachViews()
            out.setVideoSurface(surface, null)
            out.setWindowSize(WIDTH, HEIGHT)
            // never shown: without one for subtitles, the library copies each of the chip's pictures, and doesn't tell their size
            out.setSubtitlesSurface(nowhere, null)
            try {
                out.attachViews { _, fullWidth, fullHeight, width, height, sarNum, sarDen ->
                    ask { shaped(fullWidth, fullHeight, width, height, if (sarNum > 0 && sarDen > 0) sarNum.toDouble() / sarDen else 1.0) }
                }
            } catch (_: IllegalArgumentException) {
                // it has taken both, and is surprised that the second was ready at once (AWindow.onSurfaceCreated)
            }
        }

        /** One line less than there are: made larger, the last one would mix with the rubbish. */
        private fun part(seen: Int, all: Int) = if (seen in 2 until all) (seen - 1.0) / all else 1.0

        private fun shaped(fullWidth: Int, fullHeight: Int, width: Int, height: Int, pixel: Double) {
            val now = "${width}x$height of ${fullWidth}x$fullHeight, pixels $pixel"
            if (media == null || width <= 0 || height <= 0 || now == size) return
            size = now
            say(begun, "log", "pictures $now")
            // what the processor draws comes whole, with the rubbish at its sides; the chip's pictures come cut
            say(begun, "part", if (slow) listOf(part(width, fullWidth), part(height, fullHeight)) else null)
            say(begun, "size", listOf(width * pixel, height.toDouble()))
        }

        fun play(turn: Int, url: String, from: Long, processor: Set<String>) = ask {
            end()
            begun = turn
            held = false
            first = -1
            size = ""
            kind = null
            slow = processor.isNotEmpty()
            val m = Media(library(context), Uri.parse(url))
            // the library doesn't know the kind of picture before it plays: once the chip was stuck on one, the processor makes them all
            m.setHWDecoderEnabled(processor.isEmpty(), false)
            m.addOption(":network-caching=$AHEAD")
            if (from > 0) m.addOption(":start-time=${from / 1000.0}")
            media = m
            player.setEventListener { e ->
                when (e.type) {
                    MediaPlayer.Event.Opening -> say(turn, "log", "opening")
                    MediaPlayer.Event.Buffering -> if (e.buffering == 0f || e.buffering == 100f) say(turn, "log", "has ${e.buffering.toInt()} % of what it waits for")
                    MediaPlayer.Event.Playing -> {
                        say(turn, "log", "plays")
                        ask {
                            loud()
                            if (held) player.pause()
                        }
                    }
                    MediaPlayer.Event.Vout -> say(turn, "log", "draws in ${e.voutCount} place(s)")
                    MediaPlayer.Event.EndReached -> say(turn, "end", null)
                    MediaPlayer.Event.EncounteredError -> {
                        say(turn, "log", "error")
                        say(turn, "end", null)
                    }
                }
            }
            player.media = m
            player.play()
            loud()
            hands.post(tick)
        }

        fun loud() {
            player.volume = Math.round(volume * 100)
        }

        fun held(on: Boolean) = ask {
            held = on
            if (media != null && on == player.isPlaying) if (on) player.pause() else player.play()
        }

        fun stop() = ask { end() }

        private fun end() {
            hands.removeCallbacks(tick)
            val m = media ?: return
            media = null
            player.setEventListener(null)
            player.stop()
            m.release()
        }

        /** From the main thread, as all that touches [texture]. */
        fun close() {
            texture.setCallback(null)
            ask {
                end()
                player.vlcVout.detachViews()
                player.release()
                nowhere.release()
                main.post { texture.release() }
                thread.quitSafely()
            }
        }

        // Android takes the surface away in the background
        override fun onSurfaceAvailable() {
            val surface = texture.surface
            ask { show(surface) }
        }

        override fun onSurfaceCleanup() = ask { player.vlcVout.detachViews() }

        /** Where it is, several times a second. */
        private val tick = object : Runnable {
            override fun run() {
                val m = media ?: return
                val time = player.time
                val length = player.length
                if (first < 0 && time > 0) first = time
                val video = player.currentVideoTrack
                val made = if (video == null) null else m.stats?.run { displayedPictures + lostPictures } ?: 0
                // of a live channel it only knows the kind
                val rate = if (video != null && video.frameRateDen > 0) video.frameRateNum.toDouble() / video.frameRateDen else 0.0
                if (video != null && video.codec != kind) {
                    kind = video.codec
                    say(begun, "kind", kind)
                }
                // a live channel may begin at any time of its own
                say(begun, "at", listOf(if (length > 0 || first < 0) maxOf(time, 0) else time - first + 1, 0L, length, made, rate))
                hands.postDelayed(this, 200)
            }
        }
    }

    private companion object {
        /** The surface of what the library draws itself. The chip gives its pictures their own size. */
        const val WIDTH = 1920
        const val HEIGHT = 1080
        const val PATIENCE = 2000L

        /** How much it keeps before it plays, in milliseconds. */
        const val AHEAD = 800

        private var made: LibVLC? = null

        @Synchronized
        fun library(context: Context) = made ?: LibVLC(context, arrayListOf(
            "--no-spu", "--no-sub-autodetect-file", "--no-video-title-show",
            // the way that tells the picture's size, for what the processor makes too; YV12: else in 65,000 colours
            "--vout=android-display,any", "--android-display-chroma=YV12",
        )).also { made = it }
    }
}

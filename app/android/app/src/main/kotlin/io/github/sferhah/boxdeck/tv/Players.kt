package io.github.sferhah.boxdeck.tv

import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

/** What happened, in which turn (the number that came with [AndroidPlayer.open]), and its value. On the main thread only. */
typealias Tell = (String, Int, Any?) -> Unit

/** A player of Android's, for lib/players/android_engine.dart. */
interface AndroidPlayer {
    /** [processor]: the kinds of picture the processor makes, and not the device's chip. [fresh]: the player before is stuck, and its surface with
     *  it. Returns the texture's number. */
    fun open(turn: Int, url: String, from: Long, volume: Float, processor: Set<String>, fresh: Boolean): Long
    fun stop()
    fun close()
    fun held(on: Boolean)
    fun volume(value: Float)

    /** [done]: once it is there. */
    fun seek(ms: Long, done: () -> Unit)
}

/** The app's engines of one kind, each with a number and a player of its own. */
class Players(messenger: BinaryMessenger, name: String, private val make: (Tell) -> AndroidPlayer) : MethodChannel.MethodCallHandler {
    private val channel = MethodChannel(messenger, name).also { it.setMethodCallHandler(this) }
    private val all = mutableMapOf<Int, AndroidPlayer>()

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        val id = call.argument<Int>("id")!!
        val player = all.getOrPut(id) { make { what, turn, value -> channel.invokeMethod(what, listOf(id, turn, value)) } }
        when (call.method) {
            "open" -> return result.success(
                player.open(
                    call.argument<Int>("turn")!!, call.argument<String>("url")!!, call.argument<Number>("from")!!.toLong(),
                    call.argument<Double>("volume")!!.toFloat(),
                    call.argument<List<String>>("processor")!!.toSet(), call.argument<Boolean>("fresh")!!,
                )
            )
            "seek" -> return player.seek(call.argument<Number>("ms")!!.toLong()) { result.success(null) }
            "stop" -> player.stop()
            "held" -> player.held(call.argument<Boolean>("on")!!)
            "volume" -> player.volume(call.argument<Double>("volume")!!.toFloat())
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
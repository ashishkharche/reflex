package reflex

import android.os.Handler
import android.os.Looper
import android.util.Log
import java.util.concurrent.FutureTask
import reflex.kit.Session
import reflex.kit.json
import reflex.kit.socket.SocketHost

/** Debug builds only. Starts the Reflex socket host on 127.0.0.1 when the launch intent has
 *  `reflexPort`. Each request runs on the main thread through the real Core, then the screen redraws. */
object DebugSocket {
    private var host: SocketHost? = null
    private var started = false
    @Volatile private var activeModel: InventoryModel? = null

    @Synchronized
    fun startIfRequested(port: Int, model: InventoryModel) {
        activeModel = model
        if (started || port !in 1..65535) return
        started = true
        val session = Session(
            "inventory",
            { AppNode(activeModel!!.app) },
            extras = { mapOf("networkAttempts" to activeModel!!.network.attempts.json) }
        )
        val main = Handler(Looper.getMainLooper())
        Thread {
            val socket = try {
                SocketHost(session, port) { work ->
                    val task = FutureTask { work().also { activeModel?.let { it.revision++ } } }
                    main.post(task)
                    task.get()
                }
            } catch (error: java.io.IOException) {
                synchronized(this) { started = false }
                Log.e("Reflex", "socket host failed: $error")
                return@Thread
            }
            synchronized(this) { host = socket }
            Log.i("Reflex", "LISTENING 127.0.0.1:${socket.port}")
            socket.serve()
        }.apply { isDaemon = true; name = "reflex-socket-host" }.start()
    }
}

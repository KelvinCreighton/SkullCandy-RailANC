package io.github.kelvincreighton.railanc

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/**
 * After an apply that reached one earbud only: looks 1, 5 and 15 minutes later whether the second one has joined
 * (nothing announces that), and gives it its settings. A second or two each, silently; ends when the earbuds disconnect.
 */
class SecondEarbudJob : JobService() {
    private var work: Job? = null

    override fun onStartJob(params: JobParameters): Boolean {
        val app = rail
        work = app.scope.launch {
            try {
                val both = app.earbuds.bothInUse()
                if (both == true && app.store.onlyOne) {
                    app.logs.note("the second earbud joined; applying")
                    app.earbuds.apply("joined")
                }
                // still alone, busy, or the apply failed: look again later
                if (app.store.onlyOne) schedule(this@SecondEarbudJob, params.jobId - FIRST_ID + 1)
            } finally {
                jobFinished(params, false)
            }
        }
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean {
        work?.cancel()
        return false
    }

    companion object {
        private val AFTER_MINUTES = listOf(1L, 4L, 10L) // each counted from the look before it
        private const val FIRST_ID = 100

        fun schedule(context: Context, look: Int) {
            if (!context.rail.store.autoApply.value) return
            val wait = AFTER_MINUTES.getOrNull(look) ?: return
            // one id per look: rescheduling the id of the job that is running would stop it
            context.getSystemService(JobScheduler::class.java).schedule(
                JobInfo.Builder(FIRST_ID + look, ComponentName(context, SecondEarbudJob::class.java)).setMinimumLatency(wait * 60_000).build(),
            )
        }

        fun cancel(context: Context) {
            val jobs = context.getSystemService(JobScheduler::class.java)
            AFTER_MINUTES.indices.forEach { jobs.cancel(FIRST_ID + it) }
        }
    }
}

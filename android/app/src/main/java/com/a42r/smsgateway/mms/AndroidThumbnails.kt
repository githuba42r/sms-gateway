package com.a42r.smsgateway.mms

import android.graphics.Bitmap
import androidx.core.graphics.scale
import android.graphics.BitmapFactory
import java.io.ByteArrayOutputStream
import java.io.InputStream

/**
 * A 320 px JPEG preview of an inbound image. The full-resolution picture is never decoded: the bounds are read first and the decoder is
 * asked for a power-of-two subsample, so a huge image costs little memory. Anything that does not decode gives no preview.
 */
class AndroidThumbnails : ThumbnailMaker {
    override fun make(contentType: String, open: () -> InputStream?): ByteArray? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        open()?.use { BitmapFactory.decodeStream(it, null, bounds) } ?: return null
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= ThumbnailMaker.MAX_SIDE) sample *= 2
        val opts = BitmapFactory.Options().apply { inSampleSize = sample }
        val bmp = open()?.use { BitmapFactory.decodeStream(it, null, opts) } ?: return null
        try {
            val scale = ThumbnailMaker.MAX_SIDE.toFloat() / maxOf(bmp.width, bmp.height)
            val scaled = if (scale < 1f) bmp.scale(maxOf(1, (bmp.width * scale).toInt()), maxOf(1, (bmp.height * scale).toInt())) else bmp
            try {
                for (q in intArrayOf(70, 50, 35)) {
                    val out = ByteArrayOutputStream()
                    scaled.compress(Bitmap.CompressFormat.JPEG, q, out)
                    if (out.size() <= ThumbnailMaker.MAX_BYTES) return out.toByteArray()
                }
                return null
            } finally { if (scaled !== bmp) scaled.recycle() }
        } finally { bmp.recycle() }
    }
}

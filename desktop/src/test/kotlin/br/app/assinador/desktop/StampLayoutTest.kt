package br.app.assinador.desktop

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class StampLayoutTest {
    private val w = 595f
    private val h = 842f

    private fun assertInside(b: StampBox) {
        assertTrue("$b", b.left >= 0f && b.top >= 0f && b.left + b.width <= w + 0.01f && b.top + b.height <= h + 0.01f)
        assertEquals(StampLayout.WIDTH_PT / StampLayout.HEIGHT_PT, b.width / b.height, 0.001f)
    }

    @Test fun normalSizeByDefault() {
        val b = StampLayout.place(0.06f, 0.5f, 1f, w, h)
        assertEquals(300f, b.width, 0.01f); assertEquals(84f, b.height, 0.01f)
    }

    @Test fun draggingCornerScalesProportionallyKeepingOppositeCorner() {
        val s = StampLayout.place(0.2f, 0.5f, 1f, w, h)
        val bigger = StampLayout.resize(s, false, false, s.left + 360f, s.top + 100.8f, w, h)
        assertEquals(1.2f, bigger.scale, 0.001f)
        assertEquals(s.left, bigger.left, 0.01f); assertEquals(s.top, bigger.top, 0.01f)
        val smaller = StampLayout.resize(s, true, true, s.left + 90f, s.top + 25.2f, w, h)
        assertEquals(0.7f, smaller.scale, 0.001f)
        assertEquals(s.left + 300f, smaller.left + smaller.width, 0.01f)
        assertEquals(s.top + 84f, smaller.top + smaller.height, 0.01f)
    }

    @Test fun neverLeavesPageNorLimits() {
        for (x in listOf(0f, 0.55f, 1f)) for (y in listOf(0f, 0.88f, 1f)) for (l in listOf(true, false)) for (t in listOf(true, false))
            for (cx in listOf(-500f, 300f, 2000f)) for (cy in listOf(-500f, 400f, 2000f)) {
                val b = StampLayout.resize(StampLayout.place(x, y, 1f, w, h), l, t, cx, cy, w, h)
                assertInside(b)
                assertTrue(b.scale in StampLayout.MIN_SCALE..StampLayout.MAX_SCALE)
            }
    }

    @Test fun smallPageShrinksStampInsteadOfCroppingIt() {
        val b = StampLayout.place(0.5f, 0.5f, 1.8f, 200f, 100f)
        assertEquals(200f, b.width, 0.01f); assertEquals(56f, b.height, 0.01f); assertEquals(0f, b.left, 0.01f)
    }
}

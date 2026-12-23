package br.app.assinador.desktop

/** Carimbo já encaixado na página, em pontos a partir do canto superior esquerdo. */
data class StampBox(val left: Float, val top: Float, val width: Float, val height: Float, val scale: Float)

/**
 * Tamanho e posição do carimbo, usados tanto na prévia quanto na assinatura (o que se vê é o que sai no PDF).
 * x e y são frações (0..1) da página; a escala é proporcional: 1 = tamanho normal.
 */
object StampLayout {
    const val WIDTH_PT = 300f
    const val HEIGHT_PT = 84f
    const val MIN_SCALE = 0.5f
    const val MAX_SCALE = 1.8f

    /** Encaixa o carimbo inteiro na página, reduzindo-o se ela for menor que ele. */
    fun place(x: Float, y: Float, scale: Float, pageW: Float, pageH: Float): StampBox {
        val s = minOf(scale.coerceIn(MIN_SCALE, MAX_SCALE), pageW / WIDTH_PT, pageH / HEIGHT_PT)
        val w = WIDTH_PT * s
        val h = HEIGHT_PT * s
        return StampBox(
            (x * pageW).coerceIn(0f, (pageW - w).coerceAtLeast(0f)),
            (y * pageH).coerceIn(0f, (pageH - h).coerceAtLeast(0f)), w, h, s,
        )
    }

    /**
     * Redimensiona arrastando um canto até (cornerX, cornerY), em pontos. O lado oposto fica parado; se faltar
     * espaço na vertical, o carimbo desliza para continuar dentro da página. [start] é o carimbo no início do gesto.
     */
    fun resize(start: StampBox, leftCorner: Boolean, topCorner: Boolean, cornerX: Float, cornerY: Float, pageW: Float, pageH: Float): StampBox {
        val anchorX = if (leftCorner) start.left + start.width else start.left
        val anchorY = if (topCorner) start.top + start.height else start.top
        val dx = if (leftCorner) anchorX - cornerX else cornerX - anchorX
        val dy = if (topCorner) anchorY - cornerY else cornerY - anchorY
        // Projeta o arrasto na diagonal do carimbo para manter a proporção.
        val wanted = (dx * WIDTH_PT + dy * HEIGHT_PT) / (WIDTH_PT * WIDTH_PT + HEIGHT_PT * HEIGHT_PT)
        val room = (if (leftCorner) anchorX else pageW - anchorX) / WIDTH_PT
        val s = minOf(wanted.coerceIn(MIN_SCALE, MAX_SCALE), room, pageH / HEIGHT_PT)
        val w = WIDTH_PT * s
        val h = HEIGHT_PT * s
        val left = if (leftCorner) anchorX - w else anchorX
        val top = if (topCorner) anchorY - h else anchorY
        return StampBox(left.coerceAtLeast(0f), top.coerceIn(0f, (pageH - h).coerceAtLeast(0f)), w, h, s)
    }
}

package com.a42r.smsgateway.auth

import java.util.Random

/**
 * The three numbers of the approval screen (D7): the correct [n] plus two DISTINCT decoys, each 10-99 and never equal to [n], in a
 * uniformly random order. Each decoy is drawn uniformly from the numbers left, and the order is a Fisher-Yates shuffle, so neither the
 * values nor the positions say which one is right. Production passes a SecureRandom; tests pass a seeded Random.
 */
object AuthChoices {
    fun make(n: Int, random: Random): List<Int> {
        require(n in AuthRingParser.N_MIN..AuthRingParser.N_MAX)
        val pool = (AuthRingParser.N_MIN..AuthRingParser.N_MAX).filter { it != n }.toMutableList()
        val a = pool.removeAt(random.nextInt(pool.size))
        val b = pool.removeAt(random.nextInt(pool.size))
        val out = mutableListOf(n, a, b)
        for (i in out.size - 1 downTo 1) { val j = random.nextInt(i + 1); val t = out[i]; out[i] = out[j]; out[j] = t }
        return out
    }

    /** A stored list is used only if it is still a valid set for [n] (exactly once, two distinct decoys, all in range). */
    fun valid(n: Int, choices: List<Int>): Boolean = choices.size == 3 && choices.count { it == n } == 1 && choices.toSet().size == 3 &&
        choices.all { it in AuthRingParser.N_MIN..AuthRingParser.N_MAX }
}

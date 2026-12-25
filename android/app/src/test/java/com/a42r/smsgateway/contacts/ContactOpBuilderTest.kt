package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.contacts.ProviderOp.Target
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 59: the operation lists the Android book applies (JVM-testable: nothing here touches ContactsContract). */
class ContactOpBuilderTest {
    private fun change(op: ChangeOp, name: String = "Neil New", notes: String = "n", numbers: List<ContactNumber> = listOf(ContactNumber("+61412345678", "mobile"))) =
        ContactChange("c1", op, "k", "cid", name, numbers, notes)

    @Test fun addBuildsOneRawContactInTheLocalAccountWithTheMarker() {
        val ops = ContactOpBuilder.add(change(ChangeOp.Add), "cid")
        val raw = ops[0] as ProviderOp.InsertRaw
        assertEquals(null, raw.accountType); assertEquals(null, raw.accountName); assertEquals("a42r:cid", raw.sourceId)
        assertEquals(listOf(DataKinds.NAME, DataKinds.PHONE, DataKinds.NOTE), ops.drop(1).map { (it as ProviderOp.InsertData).mimetype })
        assertTrue(ops.drop(1).all { (it as ProviderOp.InsertData).raw == Target.New })
        assertEquals(mapOf("data1" to "+61412345678", "data2" to 2), (ops[2] as ProviderOp.InsertData).values)
    }

    @Test fun addWithManyNumbersAndCustomLabelAndNoNote() {
        val ops = ContactOpBuilder.add(change(ChangeOp.Add, notes = "", numbers = listOf(ContactNumber("+611", "work"), ContactNumber("+612", "my sister"), ContactNumber("+613", "main"))), "cid")
        val phones = ops.filterIsInstance<ProviderOp.InsertData>().filter { it.mimetype == DataKinds.PHONE }
        assertEquals(listOf(3, 0, 12), phones.map { it.values["data2"] })
        assertEquals("my sister", phones[1].values["data3"]); assertEquals(null, phones[0].values["data3"])
        assertTrue(ops.none { it is ProviderOp.InsertData && it.mimetype == DataKinds.NOTE })
    }

    @Test fun sourceIdIsCappedTo128() { assertEquals(128, ContactOpBuilder.sourceId("x".repeat(500)).length) }

    private val handle = ContactHandle(
        listOf(RawRef(7, "com.google", "a@x"), RawRef(5, null, null)),
        listOf(DataRowRef(70, 7, DataKinds.PHONE), DataRowRef(71, 7, DataKinds.NAME), DataRowRef(50, 5, DataKinds.PHONE), DataRowRef(51, 5, DataKinds.NOTE)),
    )

    @Test fun updateReplacesNameNumbersAndNoteAndLeavesEverythingElse() {
        val ops = ContactOpBuilder.update(change(ChangeOp.Update, "New Name", "new note", listOf(ContactNumber("+61400000009", "home"))), handle)
        assertEquals(listOf(
            ProviderOp.UpdateData(71, mapOf("data1" to "New Name")),
            ProviderOp.DeleteData(70), ProviderOp.DeleteData(50),
            ProviderOp.InsertData(Target.Existing(7), DataKinds.PHONE, mapOf("data1" to "+61400000009", "data2" to 1)),     // 7 holds the name: the primary
            ProviderOp.UpdateData(51, mapOf("data1" to "new note")),
        ), ops)
    }

    @Test fun updateWithEmptyNameAndNoteRemovesThoseRowsAndAddsMissingOnes() {
        val ops = ContactOpBuilder.update(change(ChangeOp.Update, "", "", emptyList()), handle)
        assertEquals(listOf(ProviderOp.DeleteData(71), ProviderOp.DeleteData(70), ProviderOp.DeleteData(50), ProviderOp.DeleteData(51)), ops)
        val bare = ContactHandle(listOf(RawRef(9, null, null)), emptyList())
        val ins = ContactOpBuilder.update(change(ChangeOp.Update), bare)
        assertEquals(listOf(DataKinds.NAME, DataKinds.PHONE, DataKinds.NOTE), ins.map { (it as ProviderOp.InsertData).mimetype })
        assertTrue(ins.all { (it as ProviderOp.InsertData).raw == Target.Existing(9) })
    }

    @Test fun deleteNamesExactlyTheResolvedRawContacts() {
        assertEquals(listOf(ProviderOp.DeleteRaw(7), ProviderOp.DeleteRaw(5)), ContactOpBuilder.delete(handle))
    }

    @Test fun primaryIsTheRawWithTheNameElseTheLowestId() {
        assertEquals(7L, ContactOpBuilder.primary(handle))
        assertEquals(5L, ContactOpBuilder.primary(ContactHandle(handle.rawContacts, emptyList())))
    }
}

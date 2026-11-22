package ru.kuzdikenov.fooddiary.service

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Test
import org.springframework.data.domain.Sort
import ru.kuzdikenov.fooddiary.exception.ProductSortException

class ProductSortsTest {

    @Test
    fun `builds user sort`() {
        val order = ProductSorts.user("name,desc").first()

        assertEquals("name", order.property)
        assertEquals(Sort.Direction.DESC, order.direction)
    }

    @Test
    fun `sorts user products by calories in both directions with stable ties`() {
        val tieBreaker = Sort.Order.asc("id")
        assertEquals(
            listOf(Sort.Order.asc("caloriesPer100g"), tieBreaker),
            ProductSorts.user("caloriesPer100g,asc").toList()
        )
        assertEquals(
            listOf(Sort.Order.desc("caloriesPer100g"), tieBreaker),
            ProductSorts.user("caloriesPer100g,desc").toList()
        )
    }

    @Test
    fun `builds admin owner sort`() {
        val order = ProductSorts.admin("owner,asc").first()

        assertEquals("owner.email", order.property)
        assertEquals(Sort.Direction.ASC, order.direction)
    }

    @Test
    fun `rejects unsupported sort`() {
        assertThrows(ProductSortException::class.java) {
            ProductSorts.user("unknown,asc")
        }
    }
}

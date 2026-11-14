package ru.kuzdikenov.fooddiary.service.nutrition

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import ru.kuzdikenov.api.dto.NutritionLookupResponse

class FatSecretNutritionProviderTest {

    private fun serving(
        measurement: String? = "g",
        amount: String? = "100.000",
        calories: String? = "343",
        protein: String? = "13.25",
        fat: String? = "3.40",
        carbohydrate: String? = "71.50",
    ) = FatSecretServing(
        servingDescription = "$amount $measurement",
        measurementDescription = measurement,
        metricServingAmount = amount,
        calories = calories,
        protein = protein,
        fat = fat,
        carbohydrate = carbohydrate,
    )

    @Test
    fun `prefers the 100 g serving as-is`() {
        val lookup = toProductLookup(
            "Buckwheat",
            listOf(serving(measurement = "serving", amount = "168.000", calories = "579"), serving()),
        )!!

        assertEquals("Buckwheat", lookup.name)
        assertEquals(343.0, lookup.caloriesPer100g)
        assertEquals(13.25, lookup.proteinsPer100g)
        assertEquals(3.40, lookup.fatsPer100g)
        assertEquals(71.50, lookup.carbohydratesPer100g)
        assertEquals(NutritionLookupResponse.Source.EXTERNAL_API, lookup.source)
    }

    @Test
    fun `normalizes a per-piece serving to 100 g`() {
        val lookup = toProductLookup(
            "Banana",
            listOf(serving(measurement = "banana, medium", amount = "118.000", calories = "105")),
        )!!

        assertEquals(105.0 * 100.0 / 118.0, lookup.caloriesPer100g, 1e-9)
    }

    @Test
    fun `returns null when a macronutrient is missing`() {
        assertNull(toProductLookup("X", listOf(serving(protein = null))))
        assertNull(toProductLookup("X", listOf(serving(protein = ""))))
    }

    @Test
    fun `returns null without servings or with unusable amount`() {
        assertNull(toProductLookup("X", emptyList()))
        assertNull(toProductLookup("X", listOf(serving(amount = "0"))))
        assertNull(toProductLookup("X", listOf(serving(amount = null))))
    }
}

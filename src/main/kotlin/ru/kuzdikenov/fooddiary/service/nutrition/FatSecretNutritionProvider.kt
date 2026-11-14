package ru.kuzdikenov.fooddiary.service.nutrition

import com.fasterxml.jackson.annotation.JsonFormat
import com.fasterxml.jackson.annotation.JsonIgnoreProperties
import com.fasterxml.jackson.annotation.JsonProperty
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.annotation.Qualifier
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.core.annotation.Order
import org.springframework.http.MediaType
import org.springframework.stereotype.Component
import org.springframework.util.LinkedMultiValueMap
import org.springframework.web.client.RestClient
import org.springframework.web.client.RestClientException
import org.springframework.web.client.body
import ru.kuzdikenov.api.dto.NutritionLookupResponse
import ru.kuzdikenov.fooddiary.config.properties.FatSecretProperties
import ru.kuzdikenov.fooddiary.dto.ProductLookup
import ru.kuzdikenov.fooddiary.exception.ExternalNutritionLookupException
import java.time.Instant

@Component
@Order(2)
@ConditionalOnProperty(prefix = "provider.fat-secret", name = ["enabled"], havingValue = "true")
class FatSecretNutritionProvider(
    @Qualifier("externalRestClientBuilder")
    restClientBuilder: RestClient.Builder,
    properties: FatSecretProperties,
) : NutritionProvider {

    private val log = LoggerFactory.getLogger(javaClass)

    private val apiClient = restClientBuilder
        .baseUrl(properties.baseUrl)
        .build()

    private val tokenClient = restClientBuilder
        .baseUrl(properties.tokenUrl)
        .build()

    private val clientId = properties.clientId
    private val clientSecret = properties.clientSecret

    @Volatile
    private var token: Token? = null

    override fun lookup(name: String): ProductLookup? {
        val search = call<FatSecretSearchResponse>(
            "foods.search",
            mapOf("search_expression" to name, "max_results" to CANDIDATES.toString()),
        ) ?: return null

        val candidates = search.foods?.food ?: return null
        val food = candidates.firstOrNull { it.foodType == "Generic" } ?: candidates.firstOrNull()
        val foodId = food?.foodId ?: return null

        val details = call<FatSecretFoodResponse>(
            "food.get.v2",
            mapOf("food_id" to foodId),
        ) ?: return null

        val servings = details.food?.servings?.serving ?: return null
        return toProductLookup(food.foodName?.takeIf { it.isNotBlank() } ?: name, servings)
    }

    private inline fun <reified T : Any> call(method: String, params: Map<String, String>): T? {
        val form = LinkedMultiValueMap<String, String>()
        form.add("method", method)
        form.add("format", "json")
        params.forEach { (key, value) -> form.add(key, value) }

        return try {
            apiClient.post()
                .contentType(MediaType.APPLICATION_FORM_URLENCODED)
                .headers { it.setBearerAuth(accessToken()) }
                .body(form)
                .retrieve()
                .body<T>()
        } catch (ex: RestClientException) {
            log.warn("FatSecret method {} failed: {}", method, ex.toString())
            token = null
            throw ExternalNutritionLookupException()
        }
    }

    private fun accessToken(): String {
        token?.takeIf { it.expiresAt.isAfter(Instant.now()) }?.let { return it.value }
        synchronized(this) {
            token?.takeIf { it.expiresAt.isAfter(Instant.now()) }?.let { return it.value }
            token = requestToken()
            return token!!.value
        }
    }

    private fun requestToken(): Token {
        val form = LinkedMultiValueMap<String, String>()
        form.add("grant_type", "client_credentials")
        form.add("scope", "basic")

        val response = try {
            tokenClient.post()
                .contentType(MediaType.APPLICATION_FORM_URLENCODED)
                .headers { it.setBasicAuth(clientId, clientSecret) }
                .body(form)
                .retrieve()
                .body<TokenResponse>()
        } catch (ex: RestClientException) {
            log.warn("FatSecret token request failed: {}", ex.toString())
            throw ExternalNutritionLookupException()
        }

        val value = response?.accessToken ?: run {
            log.warn("FatSecret token response has no access_token")
            throw ExternalNutritionLookupException()
        }
        return Token(value, Instant.now().plusSeconds((response.expiresIn ?: DEFAULT_TTL_SECONDS) - 60))
    }

    private data class Token(val value: String, val expiresAt: Instant)

    private data class TokenResponse(
        @JsonProperty("access_token") val accessToken: String? = null,
        @JsonProperty("expires_in") val expiresIn: Long? = null,
    )
}

@JsonIgnoreProperties(ignoreUnknown = true)
internal data class FatSecretSearchResponse(
    val foods: FatSecretFoods? = null,
)

@JsonIgnoreProperties(ignoreUnknown = true)
internal data class FatSecretFoods(
    val food: List<FatSecretFoodBrief> = emptyList(),
)

@JsonIgnoreProperties(ignoreUnknown = true)
internal data class FatSecretFoodBrief(
    @JsonProperty("food_id") val foodId: String? = null,
    @JsonProperty("food_name") val foodName: String? = null,
    @JsonProperty("food_type") val foodType: String? = null,
)

@JsonIgnoreProperties(ignoreUnknown = true)
internal data class FatSecretFoodResponse(
    val food: FatSecretFoodDetails? = null,
)

@JsonIgnoreProperties(ignoreUnknown = true)
internal data class FatSecretFoodDetails(
    @JsonProperty("food_id") val foodId: String? = null,
    val servings: FatSecretServings? = null,
)

@JsonIgnoreProperties(ignoreUnknown = true)
internal data class FatSecretServings(
    @JsonFormat(with = [JsonFormat.Feature.ACCEPT_SINGLE_VALUE_AS_ARRAY])
    val serving: List<FatSecretServing>? = null,
)

@JsonIgnoreProperties(ignoreUnknown = true)
internal data class FatSecretServing(
    @JsonProperty("serving_description") val servingDescription: String? = null,
    @JsonProperty("measurement_description") val measurementDescription: String? = null,
    @JsonProperty("metric_serving_amount") val metricServingAmount: String? = null,
    val calories: String? = null,
    val protein: String? = null,
    val fat: String? = null,
    val carbohydrate: String? = null,
)

internal fun chooseServing(servings: List<FatSecretServing>): FatSecretServing? =
    servings.firstOrNull { it.measurementDescription == "g" && it.metricServingAmount?.toDoubleOrNull() == 100.0 }
        ?: servings.firstOrNull()

internal fun toProductLookup(name: String, servings: List<FatSecretServing>): ProductLookup? {
    val serving = chooseServing(servings) ?: return null
    val amount = serving.metricServingAmount?.toDoubleOrNull()?.takeIf { it > 0 } ?: return null

    fun per100(value: String?): Double? = value?.toDoubleOrNull()?.let { it * 100.0 / amount }

    return ProductLookup(
        name = name,
        caloriesPer100g = per100(serving.calories) ?: return null,
        proteinsPer100g = per100(serving.protein) ?: return null,
        fatsPer100g = per100(serving.fat) ?: return null,
        carbohydratesPer100g = per100(serving.carbohydrate) ?: return null,
        source = NutritionLookupResponse.Source.EXTERNAL_API,
        cached = false,
    )
}

private const val DEFAULT_TTL_SECONDS = 86_400L
private const val CANDIDATES = 5

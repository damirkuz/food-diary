package ru.kuzdikenov.fooddiary.config.properties

import org.springframework.boot.context.properties.ConfigurationProperties

@ConfigurationProperties(prefix = "provider.fat-secret")
data class FatSecretProperties(
    val baseUrl: String,
    val tokenUrl: String,
    val clientId: String,
    val clientSecret: String,
    val enabled: Boolean = false,
)

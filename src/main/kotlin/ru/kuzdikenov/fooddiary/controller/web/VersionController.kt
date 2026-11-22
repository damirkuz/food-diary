package ru.kuzdikenov.fooddiary.controller.web

import org.slf4j.LoggerFactory
import org.springframework.beans.factory.annotation.Value
import org.springframework.boot.info.BuildProperties
import org.springframework.http.CacheControl
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.RequestHeader
import org.springframework.web.bind.annotation.RestController

@RestController
class VersionController(
    build: BuildProperties?,
    @Value("\${POD_NAME:\${HOSTNAME:local}}") podName: String,
) {
    private val instance = VersionResponse(build?.version ?: "local", podName)

    @GetMapping("/version")
    fun version(@RequestHeader("X-Demo-Id", required = false) demoId: String?): ResponseEntity<VersionResponse> {
        if (demoId != null && demoIdPattern.matches(demoId)) {
            logger.atInfo()
                .addKeyValue("event", "demo_version_request")
                .addKeyValue("demo_id", demoId)
                .addKeyValue("version", instance.version)
                .addKeyValue("pod", instance.pod)
                .log("Version request received")
        }

        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(instance)
    }

    data class VersionResponse(val version: String, val pod: String)

    companion object {
        private val logger = LoggerFactory.getLogger(VersionController::class.java)
        private val demoIdPattern = Regex("[0-9a-f]{32}")
    }
}

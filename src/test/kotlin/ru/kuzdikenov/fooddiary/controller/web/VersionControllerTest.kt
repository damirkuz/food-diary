package ru.kuzdikenov.fooddiary.controller.web

import org.junit.jupiter.api.Test
import org.springframework.boot.info.BuildProperties
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get
import org.springframework.test.web.servlet.result.MockMvcResultMatchers.*
import org.springframework.test.web.servlet.setup.MockMvcBuilders.standaloneSetup
import java.util.Properties

class VersionControllerTest {
    @Test
    fun `version response identifies the build and pod and cannot be cached`() {
        val build = BuildProperties(Properties().apply { setProperty("version", "1.0.10") })
        val mvc = standaloneSetup(VersionController(build, "food-diary-candidate-abc")).build()

        mvc.perform(get("/version"))
            .andExpect(status().isOk)
            .andExpect(header().string("Cache-Control", "no-store"))
            .andExpect(content().json("""{"version":"1.0.10","pod":"food-diary-candidate-abc"}"""))
    }
}

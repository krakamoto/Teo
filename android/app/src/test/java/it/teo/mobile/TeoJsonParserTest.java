package it.teo.mobile;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;

public class TeoJsonParserTest {

    @Test
    public void parseHealthSupportsTeoAndLegacyFields() {
        TeoModels.HealthStatus teo = TeoJsonParser.parseHealth(
            "{\"status\":\"ok\",\"ok\":true,\"version\":\"2.1.0\",\"vision_model\":\"gemini-4-carbon-medium\"}"
        );
        assertTrue(teo.isHealthy());
        assertEquals("ok", teo.status);
        assertEquals("2.1.0", teo.version);
        assertEquals("gemini-4-carbon-medium", teo.visionModel);

        TeoModels.HealthStatus statusOnly = TeoJsonParser.parseHealth("{\"status\":\"OK\"}");
        assertTrue(statusOnly.isHealthy());

        TeoModels.HealthStatus legacy = TeoJsonParser.parseHealth("{\"ok\":true,\"aiModel\":\"gemini-legacy\"}");
        assertTrue(legacy.isHealthy());
        assertEquals("gemini-legacy", legacy.visionModel);

        TeoModels.HealthStatus invalid = TeoJsonParser.parseHealth("{bad json");
        assertFalse(invalid.isHealthy());
    }

    @Test
    public void parseAuthStatusSupportsSnakeAndCamelCase() {
        TeoModels.AuthStatus snake = TeoJsonParser.parseAuthStatus(
            "{\"password_required\":true,\"authenticated\":false,\"is_localhost\":false}"
        );
        assertTrue(snake.passwordRequired);
        assertFalse(snake.authenticated);
        assertFalse(snake.isLocalhost);

        TeoModels.AuthStatus camel = TeoJsonParser.parseAuthStatus(
            "{\"passwordRequired\":true,\"authenticated\":true,\"isLocalhost\":true}"
        );
        assertTrue(camel.passwordRequired);
        assertTrue(camel.authenticated);
        assertTrue(camel.isLocalhost);

        TeoModels.AuthStatus inferred = TeoJsonParser.parseAuthStatus("{\"password_required\":true}");
        assertTrue(inferred.passwordRequired);
        assertFalse(inferred.authenticated);
    }

    @Test
    public void parseAndCacheCoursesSupportsTeoObjectsAndFallback() {
        String json = "{\"courses\":["
            + "{\"id\":\"0191a-course-1\",\"name\":\"Analisi 1\",\"obsidian_folder\":\"Analisi 1\",\"total_lessons\":12},"
            + "{\"id\":\"\",\"course\":\"Fisica Generale\",\"totalLessons\":4},"
            + "{\"id\":\"ignored\",\"name\":\"   \"}"
            + "]}";
        List<TeoModels.CourseItem> parsed = TeoJsonParser.parseCoursesResponse(json);
        assertEquals(2, parsed.size());
        assertEquals("0191a-course-1", parsed.get(0).id);
        assertEquals("Analisi 1", parsed.get(0).name);
        assertEquals("Analisi 1", parsed.get(0).obsidianFolder);
        assertEquals(12, parsed.get(0).totalLessons);
        assertEquals("Fisica Generale", parsed.get(1).name);
        assertEquals(4, parsed.get(1).totalLessons);

        String serialized = TeoJsonParser.serializeCourses(parsed);
        List<TeoModels.CourseItem> restored = TeoJsonParser.deserializeCourses(serialized);
        assertEquals(2, restored.size());
        assertEquals("0191a-course-1", restored.get(0).id);
        assertEquals("Analisi 1", restored.get(0).name);
        assertEquals(12, restored.get(0).totalLessons);

        TeoModels.CourseItem single = TeoJsonParser.parseCourse(
            "{\"course\":{\"id\":\"c-99\",\"name\":\"Algebra Lineare\",\"obsidian_folder\":\"Algebra\",\"total_lessons\":0}}"
        );
        assertNotNull(single);
        assertEquals("c-99", single.id);
        assertEquals("Algebra Lineare", single.name);
    }

    @Test
    public void parseLessonsAndDisplayLabels() {
        TeoModels.LessonItem auto = TeoModels.LessonItem.automaticNew();
        assertTrue(auto.isAutomaticNew());
        assertEquals("Nuova lezione (automatica)", auto.displayLabel());

        String json = "{\"course\":{\"id\":\"c1\",\"name\":\"Analisi\"},\"lessons\":["
            + "{\"id\":\"l-1\",\"position\":1,\"number_prefix\":\"001\",\"title\":\"Limiti e continuità\"},"
            + "{\"id\":\"l-2\",\"position\":2,\"number_prefix\":\"\",\"title\":\"Derivate\"},"
            + "{\"id\":\"l-3\",\"position\":0,\"number_prefix\":\"003\",\"title\":\"\"},"
            + "{\"id\":\"l-4\",\"position\":0,\"number_prefix\":\"\",\"title\":\"Integrali\"}"
            + "]}";
        List<TeoModels.LessonItem> lessons = TeoJsonParser.parseLessonsResponse(json);
        assertEquals(4, lessons.size());
        assertEquals("001 — Limiti e continuità", lessons.get(0).displayLabel());
        assertEquals("2. Derivate", lessons.get(1).displayLabel());
        assertEquals("003", lessons.get(2).displayLabel());
        assertEquals("Integrali", lessons.get(3).displayLabel());

        String cached = TeoJsonParser.serializeLessons(lessons);
        List<TeoModels.LessonItem> restored = TeoJsonParser.deserializeLessons(cached);
        assertEquals(4, restored.size());
        assertEquals("001 — Limiti e continuità", restored.get(0).displayLabel());
    }

    @Test
    public void parseJobsListSupportsTeoJobsAndLegacyRows() {
        String teoJson = "{\"jobs\":["
            + "{\"id\":\"j1\",\"status\":\"saved\",\"course_name\":\"Analisi 1\",\"lesson_date\":\"2026-12-01\",\"title\":\"Teorema di Rolle\",\"note_count\":2,\"target_lesson_id\":\"l-2\"},"
            + "{\"id\":\"j2\",\"status\":\"cancelled\",\"course_name\":\"Fisica\",\"requested_title\":\"Cinematica\",\"error\":\"Annullato dall'utente\"}"
            + "],\"total\":2}";
        List<TeoModels.JobSummary> jobs = TeoJsonParser.parseJobsListResponse(teoJson);
        assertEquals(2, jobs.size());
        assertEquals("saved", jobs.get(0).status);
        assertEquals("Analisi 1", jobs.get(0).courseName);
        assertEquals("Teorema di Rolle", jobs.get(0).title);
        assertEquals(2, jobs.get(0).noteCount);
        assertEquals("l-2", jobs.get(0).targetLessonId);
        assertEquals("cancelled", jobs.get(1).status);
        assertEquals("Cinematica", jobs.get(1).title);

        String legacyJson = "{\"rows\":[{\"id\":\"j3\",\"status\":\"completed\",\"course\":\"Chimica\",\"result_title\":\"Stechiometria\"}]}";
        List<TeoModels.JobSummary> legacy = TeoJsonParser.parseJobsListResponse(legacyJson);
        assertEquals(1, legacy.size());
        assertEquals("Chimica", legacy.get(0).courseName);
        assertEquals("Stechiometria", legacy.get(0).title);
    }

    @Test
    public void parseJobDetailSupportsTopLevelAndNestedFields() {
        String json = "{\"job\":{"
            + "\"id\":\"job-1\","
            + "\"status\":\"completed\","
            + "\"course_id\":\"c-1\","
            + "\"course_name\":\"Fisica 1\","
            + "\"lesson_date\":\"2026-11-28\","
            + "\"target_lesson_id\":\"l-9\","
            + "\"markdown\":\"# Fallback\","
            + "\"notes\":["
            + "  {\"title\":\"Dinamica\",\"summary\":\"Leggi di Newton\",\"markdown\":\"# Dinamica\\n$F=ma$\"},"
            + "  {\"title\":\"Lavoro ed Energia\",\"summary\":\"Teorema energia cinetica\",\"markdown\":\"# Energia\"}"
            + "],"
            + "\"warnings\":[\"Formula parzialmente sfocata\"],"
            + "\"links\":[{\"target\":\"Vettori\",\"exists\":true},{\"target\":\"Forze conservative\",\"exists\":false}],"
            + "\"figures\":[{\"id\":\"fig-1\",\"filename\":\"fig-1.png\"}],"
            + "\"vault_paths\":[\"Fisica 1/009 Dinamica.md\"],"
            + "\"result_json\":{\"title\":\"Dinamica ed Energia\",\"ai\":{\"usage\":{\"inputTokens\":1200,\"outputTokens\":450,\"cachedInputTokens\":100}}}"
            + "}}";
        TeoModels.JobDetail detail = TeoJsonParser.parseJobDetailResponse(json);
        assertNotNull(detail);
        assertEquals("job-1", detail.id);
        assertEquals("completed", detail.status);
        assertEquals("c-1", detail.courseId);
        assertEquals("Fisica 1", detail.courseName);
        assertEquals("l-9", detail.targetLessonId);
        assertEquals("Dinamica ed Energia", detail.title);
        assertEquals(2, detail.notes.size());
        assertEquals("Dinamica", detail.notes.get(0).title);
        assertEquals(1, detail.warnings.size());
        assertEquals("Formula parzialmente sfocata", detail.warnings.get(0));
        assertEquals(2, detail.links.size());
        assertTrue(detail.links.get(0).exists);
        assertFalse(detail.links.get(1).exists);
        assertEquals(1, detail.figureCount);
        assertEquals(Collections.singletonList("Fisica 1/009 Dinamica.md"), detail.vaultPaths);
        assertTrue(detail.aiUsageSummary.contains("1200"));
    }

    @Test
    public void buildUpdateMarkdownPayloadSingleAndMultiNote() {
        String single = TeoJsonParser.buildUpdateMarkdownPayload("# Solo una nota", null);
        assertEquals("{\"markdown\":\"# Solo una nota\"}", single);

        List<TeoModels.JobNote> multiNotes = Arrays.asList(
            new TeoModels.JobNote("Nota A", "", "# A\ncontenuto"),
            new TeoModels.JobNote("Nota B", "", "# B\naltro")
        );
        String multi = TeoJsonParser.buildUpdateMarkdownPayload("# Ignored", multiNotes);
        assertTrue(multi.contains("\"notes\":["));
        assertTrue(multi.contains("\"title\":\"Nota A\""));
        assertTrue(multi.contains("\"markdown\":\"# B\\naltro\""));
        assertFalse(multi.contains("# Ignored"));
    }

    @Test
    public void buildSaveToVaultAndParseResponse() {
        assertEquals("{}", TeoJsonParser.buildSaveToVaultPayload("", ""));
        String payload = TeoJsonParser.buildSaveToVaultPayload("c-1", "l-2");
        assertTrue(payload.contains("\"course_id\":\"c-1\""));
        assertTrue(payload.contains("\"target_lesson_id\":\"l-2\""));

        TeoModels.SaveVaultResult teoRes = TeoJsonParser.parseSaveVaultResponse(
            "{\"vault_paths\":[\"Analisi/001.md\",\"Analisi/002.md\"],\"message\":\"2 note salvate nel vault.\"}"
        );
        assertEquals(2, teoRes.vaultPaths.size());
        assertEquals("2 note salvate nel vault.", teoRes.message);

        TeoModels.SaveVaultResult legacyRes = TeoJsonParser.parseSaveVaultResponse(
            "{\"vaultPaths\":[\"Analisi/001.md\"]}"
        );
        assertEquals(1, legacyRes.vaultPaths.size());
    }

    @Test
    public void parseErrorMessageSupportsErrorAndDetail() {
        assertEquals("File non valido", TeoJsonParser.parseErrorMessage("{\"error\":\"File non valido\"}"));
        assertEquals("Password errata", TeoJsonParser.parseErrorMessage("{\"detail\":\"Password errata\"}"));
        assertEquals("", TeoJsonParser.parseErrorMessage("not json"));
    }

    @Test
    public void parseModelsSettingsQuotaAndModelMultipartField() {
        String modelsJson = "{\"models\":[{\"id\":\"gemini-4-carbon-medium\",\"label\":\"Gemini 4 Carbon (Medium)\"},{\"id\":\"gemini-4-neon-medium\",\"label\":\"Gemini 4 Neon (Medium)\"}]}";
        List<TeoModels.AiModelItem> models = TeoJsonParser.parseModelsResponse(modelsJson);
        assertEquals(2, models.size());
        assertEquals("gemini-4-carbon-medium", models.get(0).id);

        List<TeoModels.AiModelItem> restored = TeoJsonParser.deserializeModels(TeoJsonParser.serializeModels(models));
        assertEquals(2, restored.size());
        assertEquals("Gemini 4 Neon (Medium)", restored.get(1).label);

        assertEquals("gemini-4-carbon-medium", TeoJsonParser.parseVisionModelSetting("{\"settings\":{\"vision_model\":\"gemini-4-carbon-medium\"}}"));
        assertTrue(TeoJsonParser.buildVisionModelSettingPayload("gemini-4-neon-medium").contains("\"vision_model\":\"gemini-4-neon-medium\""));

        String quotaJson = "{\"available\":true,\"plan_tier\":\"AI Pro\",\"pools\":[{\"id\":\"gemini\",\"label\":\"Gemini\",\"windows\":[{\"window\":\"5h\",\"label\":\"Finestra 5h\",\"remaining_pct\":84.5,\"reset_in_seconds\":3600}]}]}";
        TeoModels.QuotaSummary q = TeoJsonParser.parseQuotaResponse(quotaJson);
        assertTrue(q.available);
        assertEquals("AI Pro", q.planTier);
        assertEquals(1, q.pools.size());
        assertEquals(84.5f, q.pools.get(0).windows.get(0).remainingPct, 0.01f);

        TeoModels.UploadQueueItem item = new TeoModels.UploadQueueItem();
        item.model = "gemini-4-neon-medium";
        assertEquals("gemini-4-neon-medium", TeoJsonParser.buildMultipartFields(item).get("model"));
    }
}

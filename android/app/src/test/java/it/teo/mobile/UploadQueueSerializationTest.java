package it.teo.mobile;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.util.Collections;
import java.util.List;
import java.util.Map;

public class UploadQueueSerializationTest {

    @Test
    public void queueRoundTripPreservesCourseAndLessonIds() {
        TeoModels.UploadQueueItem item = new TeoModels.UploadQueueItem();
        item.id = "q-1";
        item.status = "pending";
        item.attempts = 2;
        item.createdAt = 1733072400000L;
        item.error = "Timeout temporaneo";
        item.courseId = "0191a-course-uuid";
        item.course = "Analisi 1";
        item.lessonId = "0191a-lesson-uuid";
        item.lessonTitle = "004 — Serie numeriche";
        item.lessonDate = "2026-12-01";
        item.title = "Criterio del rapporto";
        item.tags = "serie, analisi";
        item.userNotes = "Evidenzia esempi";
        item.files.add(new TeoModels.UploadQueueFile("/data/user/0/it.teo.mobile/files/outbox/q-1/001-foto.jpg", "001-foto.jpg", "image/jpeg"));
        item.files.add(new TeoModels.UploadQueueFile("/data/user/0/it.teo.mobile/files/outbox/q-1/002-dispensa.pdf", "002-dispensa.pdf", "application/pdf"));

        String json = TeoJsonParser.serializeQueue(Collections.singletonList(item));
        assertTrue(json.contains("\"course_id\":\"0191a-course-uuid\""));
        assertTrue(json.contains("\"lesson_id\":\"0191a-lesson-uuid\""));
        assertTrue(json.contains("\"lesson_title\":\"004 — Serie numeriche\""));

        List<TeoModels.UploadQueueItem> restoredList = TeoJsonParser.deserializeQueue(json);
        assertEquals(1, restoredList.size());
        TeoModels.UploadQueueItem restored = restoredList.get(0);
        assertEquals("q-1", restored.id);
        assertEquals("pending", restored.status);
        assertEquals(2, restored.attempts);
        assertEquals(1733072400000L, restored.createdAt);
        assertEquals("Timeout temporaneo", restored.error);
        assertEquals("0191a-course-uuid", restored.courseId);
        assertEquals("Analisi 1", restored.course);
        assertEquals("0191a-lesson-uuid", restored.lessonId);
        assertEquals("004 — Serie numeriche", restored.lessonTitle);
        assertEquals("2026-12-01", restored.lessonDate);
        assertEquals("Criterio del rapporto", restored.title);
        assertEquals("serie, analisi", restored.tags);
        assertEquals("Evidenzia esempi", restored.userNotes);
        assertEquals(2, restored.files.size());
        assertEquals("application/pdf", restored.files.get(1).mimeType);
    }

    @Test
    public void buildMultipartFieldsIncludesCourseIdAndOptionalLessonId() {
        TeoModels.UploadQueueItem withLesson = new TeoModels.UploadQueueItem();
        withLesson.courseId = "course-uuid-1";
        withLesson.course = "Fisica 1";
        withLesson.lessonId = "lesson-uuid-7";
        withLesson.lessonDate = "2026-12-01";
        withLesson.title = "Moto armonico";
        withLesson.tags = "meccanica";
        withLesson.userNotes = "Includi grafici";

        Map<String, String> fieldsWithLesson = TeoJsonParser.buildMultipartFields(withLesson);
        assertEquals("course-uuid-1", fieldsWithLesson.get("course_id"));
        assertEquals("Fisica 1", fieldsWithLesson.get("course"));
        assertEquals("lesson-uuid-7", fieldsWithLesson.get("lesson_id"));
        assertEquals("2026-12-01", fieldsWithLesson.get("lesson_date"));
        assertEquals("Moto armonico", fieldsWithLesson.get("title"));
        assertEquals("meccanica", fieldsWithLesson.get("tags"));
        assertEquals("Includi grafici", fieldsWithLesson.get("user_notes"));

        TeoModels.UploadQueueItem withoutLesson = new TeoModels.UploadQueueItem();
        withoutLesson.courseId = "course-uuid-1";
        withoutLesson.course = "Fisica 1";
        withoutLesson.lessonId = "";
        Map<String, String> fieldsWithoutLesson = TeoJsonParser.buildMultipartFields(withoutLesson);
        assertEquals("course-uuid-1", fieldsWithoutLesson.get("course_id"));
        assertEquals("Fisica 1", fieldsWithoutLesson.get("course"));
        assertFalse(fieldsWithoutLesson.containsKey("lesson_id"));

        TeoModels.UploadQueueItem localFallback = new TeoModels.UploadQueueItem();
        localFallback.courseId = "";
        localFallback.course = "Corso Offline";
        Map<String, String> fieldsLocal = TeoJsonParser.buildMultipartFields(localFallback);
        assertFalse(fieldsLocal.containsKey("course_id"));
        assertEquals("Corso Offline", fieldsLocal.get("course"));
        assertFalse(fieldsLocal.containsKey("lesson_id"));
    }
}

package it.teo.mobile;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

final class TeoJsonParser {
    private static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();

    private TeoJsonParser() {
    }

    static TeoModels.HealthStatus parseHealth(String json) {
        JsonObject root = parseObject(json);
        if (root == null) {
            return new TeoModels.HealthStatus(false, "", "", "");
        }
        String status = getString(root, "status");
        boolean ok = getBoolean(root, "ok", false) || "ok".equalsIgnoreCase(status);
        String visionModel = firstNonEmpty(
            getString(root, "vision_model"),
            getString(root, "visionModel"),
            getString(root, "aiModel")
        );
        String version = getString(root, "version");
        return new TeoModels.HealthStatus(ok, status, visionModel, version);
    }

    static TeoModels.AuthStatus parseAuthStatus(String json) {
        JsonObject root = parseObject(json);
        if (root == null) {
            return new TeoModels.AuthStatus(false, false, false);
        }
        boolean passwordRequired = hasNonNull(root, "password_required")
            ? getBoolean(root, "password_required", false)
            : getBoolean(root, "passwordRequired", false);
        boolean isLocalhost = hasNonNull(root, "is_localhost")
            ? getBoolean(root, "is_localhost", false)
            : getBoolean(root, "isLocalhost", false);
        boolean authenticated = hasNonNull(root, "authenticated")
            ? getBoolean(root, "authenticated", !passwordRequired)
            : !passwordRequired;
        return new TeoModels.AuthStatus(passwordRequired, authenticated, isLocalhost);
    }

    static String buildLoginPayload(String password) {
        JsonObject payload = new JsonObject();
        payload.addProperty("password", password == null ? "" : password);
        return GSON.toJson(payload);
    }

    static String buildCreateCoursePayload(String name) {
        JsonObject payload = new JsonObject();
        payload.addProperty("name", name == null ? "" : name.trim());
        return GSON.toJson(payload);
    }

    static TeoModels.CourseItem parseCourse(String json) {
        JsonObject root = parseObject(json);
        if (root == null) return null;
        JsonObject courseObj = getObject(root, "course");
        if (courseObj == null) courseObj = root;
        return parseCourseObject(courseObj);
    }

    static List<TeoModels.CourseItem> parseCoursesResponse(String json) {
        List<TeoModels.CourseItem> courses = new ArrayList<>();
        JsonObject root = parseObject(json);
        if (root == null) return courses;
        JsonArray array = getArray(root, "courses");
        if (array == null) return courses;
        for (int i = 0; i < array.size(); i += 1) {
            JsonElement el = array.get(i);
            if (!el.isJsonObject()) continue;
            TeoModels.CourseItem item = parseCourseObject(el.getAsJsonObject());
            if (item != null && !item.name.isEmpty()) {
                courses.add(item);
            }
        }
        return courses;
    }

    private static TeoModels.CourseItem parseCourseObject(JsonObject obj) {
        if (obj == null) return null;
        String id = getString(obj, "id");
        String name = firstNonEmpty(getString(obj, "name"), getString(obj, "course"));
        if (name.isEmpty()) return null;
        String obsidianFolder = firstNonEmpty(getString(obj, "obsidian_folder"), getString(obj, "obsidianFolder"));
        int totalLessons = hasNonNull(obj, "total_lessons")
            ? getInt(obj, "total_lessons", 0)
            : getInt(obj, "totalLessons", 0);
        return new TeoModels.CourseItem(id, name, obsidianFolder, totalLessons);
    }

    static String serializeCourses(List<TeoModels.CourseItem> courses) {
        JsonArray array = new JsonArray();
        if (courses != null) {
            for (TeoModels.CourseItem item : courses) {
                if (item == null || item.isPlaceholder() || item.name.isEmpty()) continue;
                JsonObject obj = new JsonObject();
                obj.addProperty("id", item.id);
                obj.addProperty("name", item.name);
                obj.addProperty("obsidian_folder", item.obsidianFolder);
                obj.addProperty("total_lessons", item.totalLessons);
                array.add(obj);
            }
        }
        return GSON.toJson(array);
    }

    static List<TeoModels.CourseItem> deserializeCourses(String json) {
        List<TeoModels.CourseItem> courses = new ArrayList<>();
        JsonArray array = parseArray(json);
        if (array == null) return courses;
        for (int i = 0; i < array.size(); i += 1) {
            JsonElement el = array.get(i);
            if (el.isJsonObject()) {
                TeoModels.CourseItem item = parseCourseObject(el.getAsJsonObject());
                if (item != null) courses.add(item);
            } else if (el.isJsonPrimitive() && el.getAsJsonPrimitive().isString()) {
                String name = el.getAsString().trim();
                if (!name.isEmpty()) {
                    courses.add(new TeoModels.CourseItem("", name, "", 0));
                }
            }
        }
        return courses;
    }

    static List<TeoModels.LessonItem> parseLessonsResponse(String json) {
        List<TeoModels.LessonItem> lessons = new ArrayList<>();
        JsonObject root = parseObject(json);
        if (root == null) return lessons;
        JsonArray array = getArray(root, "lessons");
        if (array == null) return lessons;
        for (int i = 0; i < array.size(); i += 1) {
            JsonElement el = array.get(i);
            if (!el.isJsonObject()) continue;
            JsonObject obj = el.getAsJsonObject();
            String id = getString(obj, "id");
            if (id.isEmpty()) continue;
            int position = getInt(obj, "position", 0);
            String numberPrefix = firstNonEmpty(getString(obj, "number_prefix"), getString(obj, "numberPrefix"));
            String title = getString(obj, "title");
            lessons.add(new TeoModels.LessonItem(id, position, numberPrefix, title));
        }
        return lessons;
    }

    static String serializeLessons(List<TeoModels.LessonItem> lessons) {
        JsonArray array = new JsonArray();
        if (lessons != null) {
            for (TeoModels.LessonItem item : lessons) {
                if (item == null || item.isAutomaticNew()) continue;
                JsonObject obj = new JsonObject();
                obj.addProperty("id", item.id);
                obj.addProperty("position", item.position);
                obj.addProperty("number_prefix", item.numberPrefix);
                obj.addProperty("title", item.title);
                array.add(obj);
            }
        }
        return GSON.toJson(array);
    }

    static List<TeoModels.LessonItem> deserializeLessons(String json) {
        List<TeoModels.LessonItem> lessons = new ArrayList<>();
        JsonArray array = parseArray(json);
        if (array == null) return lessons;
        for (int i = 0; i < array.size(); i += 1) {
            JsonElement el = array.get(i);
            if (!el.isJsonObject()) continue;
            JsonObject obj = el.getAsJsonObject();
            String id = getString(obj, "id");
            if (id.isEmpty()) continue;
            int position = getInt(obj, "position", 0);
            String numberPrefix = firstNonEmpty(getString(obj, "number_prefix"), getString(obj, "numberPrefix"));
            String title = getString(obj, "title");
            lessons.add(new TeoModels.LessonItem(id, position, numberPrefix, title));
        }
        return lessons;
    }

    static List<TeoModels.JobSummary> parseJobsListResponse(String json) {
        List<TeoModels.JobSummary> result = new ArrayList<>();
        JsonObject root = parseObject(json);
        if (root == null) return result;
        JsonArray jobs = getArray(root, "jobs");
        if (jobs == null) jobs = getArray(root, "rows");
        if (jobs == null) return result;
        for (int i = 0; i < jobs.size(); i += 1) {
            JsonElement el = jobs.get(i);
            if (!el.isJsonObject()) continue;
            JsonObject job = el.getAsJsonObject();
            String id = getString(job, "id");
            String status = firstNonEmpty(getString(job, "status"), "uploaded");
            String courseName = firstNonEmpty(getString(job, "course_name"), getString(job, "course"));
            String title = firstNonEmpty(
                getString(job, "result_title"),
                getString(job, "title"),
                getString(job, "requested_title"),
                courseName,
                "Elaborazione senza titolo"
            );
            String lessonDate = getString(job, "lesson_date");
            int noteCount = getInt(job, "note_count", 0);
            if (noteCount <= 0) {
                JsonArray topNotes = getArray(job, "notes");
                if (topNotes != null && topNotes.size() > 0) {
                    noteCount = topNotes.size();
                } else {
                    JsonObject resultObj = getNestedObject(job, "result_json");
                    JsonArray nestedNotes = resultObj == null ? null : getArray(resultObj, "notes");
                    noteCount = nestedNotes != null && nestedNotes.size() > 0 ? nestedNotes.size() : 1;
                }
            }
            String error = getString(job, "error");
            String targetLessonId = firstNonEmpty(getString(job, "target_lesson_id"), getString(job, "targetLessonId"));
            result.add(new TeoModels.JobSummary(id, status, title, courseName, lessonDate, noteCount, error, targetLessonId));
        }
        return result;
    }

    static TeoModels.JobDetail parseJobDetailResponse(String json) {
        JsonObject root = parseObject(json);
        if (root == null) return null;
        JsonObject job = getObject(root, "job");
        if (job == null) job = root;

        String id = getString(job, "id");
        String status = getString(job, "status");
        String courseId = firstNonEmpty(getString(job, "course_id"), getString(job, "courseId"));
        String courseName = firstNonEmpty(getString(job, "course_name"), getString(job, "course"));
        String lessonDate = getString(job, "lesson_date");
        String targetLessonId = firstNonEmpty(getString(job, "target_lesson_id"), getString(job, "targetLessonId"));
        String error = getString(job, "error");
        String markdown = getString(job, "markdown");

        JsonObject resultJson = getNestedObject(job, "result_json");
        String resultTitle = resultJson == null ? "" : getString(resultJson, "title");
        String title = firstNonEmpty(
            resultTitle,
            getString(job, "result_title"),
            getString(job, "title"),
            getString(job, "requested_title"),
            courseName,
            "Dettaglio elaborazione"
        );

        JsonArray rawNotes = getNestedArray(job, "notes");
        if (rawNotes == null && resultJson != null) {
            rawNotes = getArray(resultJson, "notes");
        }
        List<TeoModels.JobNote> notes = new ArrayList<>();
        if (rawNotes != null) {
            for (int i = 0; i < rawNotes.size(); i += 1) {
                JsonElement el = rawNotes.get(i);
                if (!el.isJsonObject()) continue;
                JsonObject n = el.getAsJsonObject();
                notes.add(new TeoModels.JobNote(
                    firstNonEmpty(getString(n, "title"), "Nota " + (i + 1)),
                    getString(n, "summary"),
                    getString(n, "markdown")
                ));
            }
        }

        JsonArray rawWarnings = getNestedArray(job, "warnings");
        if (rawWarnings == null) rawWarnings = getNestedArray(job, "warnings_json");
        List<String> warnings = extractStringArray(rawWarnings);

        JsonArray rawLinks = getNestedArray(job, "links");
        if (rawLinks == null) rawLinks = getNestedArray(job, "links_json");
        List<TeoModels.JobLink> links = new ArrayList<>();
        if (rawLinks != null) {
            for (int i = 0; i < rawLinks.size(); i += 1) {
                JsonElement el = rawLinks.get(i);
                if (el.isJsonObject()) {
                    JsonObject l = el.getAsJsonObject();
                    String target = getString(l, "target");
                    if (!target.isEmpty()) {
                        links.add(new TeoModels.JobLink(target, getBoolean(l, "exists", false)));
                    }
                } else if (el.isJsonPrimitive() && el.getAsJsonPrimitive().isString()) {
                    String target = el.getAsString();
                    if (!target.isEmpty()) {
                        links.add(new TeoModels.JobLink(target, false));
                    }
                }
            }
        }

        JsonArray rawFigures = getNestedArray(job, "figures");
        if (rawFigures == null && resultJson != null) {
            rawFigures = getArray(resultJson, "figures");
        }
        int figureCount = rawFigures != null ? rawFigures.size() : getInt(job, "figure_count", 0);

        JsonArray rawVaultPaths = getNestedArray(job, "vault_paths");
        if (rawVaultPaths == null) rawVaultPaths = getNestedArray(job, "vaultPaths");
        if (rawVaultPaths == null) rawVaultPaths = getNestedArray(job, "vault_paths_json");
        List<String> vaultPaths = extractStringArray(rawVaultPaths);

        String aiUsageSummary = "";
        String imageSummary = "";
        String pdfSummary = "";
        JsonObject aiInfo = getObject(job, "ai");
        if (aiInfo == null && resultJson != null) aiInfo = getObject(resultJson, "ai");
        if (aiInfo != null) {
            JsonObject usage = getObject(aiInfo, "usage");
            if (usage != null) {
                int inputTokens = getInt(usage, "inputTokens", 0);
                int outputTokens = getInt(usage, "outputTokens", 0);
                int cachedTokens = getInt(usage, "cachedInputTokens", 0);
                aiUsageSummary = "Token AI: input " + inputTokens + " · output " + outputTokens
                    + (cachedTokens > 0 ? " · cache " + cachedTokens : "");
            }
            JsonArray imageProcessing = getArray(aiInfo, "imageProcessing");
            if (imageProcessing != null && imageProcessing.size() > 0) {
                int cropped = 0;
                for (int i = 0; i < imageProcessing.size(); i += 1) {
                    JsonElement el = imageProcessing.get(i);
                    if (el.isJsonObject() && getBoolean(el.getAsJsonObject(), "cropApplied", false)) {
                        cropped += 1;
                    }
                }
                imageSummary = "Immagini: " + imageProcessing.size() + " · ritagliate: " + cropped;
            }
            JsonObject pdfStats = getObject(aiInfo, "pdf");
            if (pdfStats != null && getInt(pdfStats, "pdfCount", 0) > 0) {
                int pdfCount = getInt(pdfStats, "pdfCount", 0);
                int totalPages = getInt(pdfStats, "totalPages", 0);
                int pdfParts = getInt(pdfStats, "analysisParts", 0);
                int textPages = getInt(pdfStats, "textPages", 0);
                int renderedPages = getInt(pdfStats, "renderedPages", 0);
                int figurePages = getInt(pdfStats, "figurePages", 0);
                pdfSummary = "PDF: " + pdfCount + " · " + totalPages + " pagine"
                    + (pdfParts > 0 ? " · " + pdfParts + " parti" : "")
                    + " (" + textPages + " testo, " + renderedPages + " immagini, " + figurePages + " figure)";
            }
        }

        return new TeoModels.JobDetail(
            id,
            status,
            title,
            courseId,
            courseName,
            lessonDate,
            targetLessonId,
            error,
            markdown,
            notes,
            warnings,
            links,
            figureCount,
            vaultPaths,
            aiUsageSummary,
            imageSummary,
            pdfSummary
        );
    }

    static String buildUpdateMarkdownPayload(String singleMarkdown, List<TeoModels.JobNote> notes) {
        JsonObject payload = new JsonObject();
        if (notes != null && notes.size() > 1) {
            JsonArray arr = new JsonArray();
            for (TeoModels.JobNote note : notes) {
                if (note == null) continue;
                JsonObject obj = new JsonObject();
                obj.addProperty("title", note.title);
                obj.addProperty("markdown", note.markdown);
                arr.add(obj);
            }
            payload.add("notes", arr);
        } else {
            String value = singleMarkdown;
            if ((value == null || value.isEmpty()) && notes != null && !notes.isEmpty()) {
                value = notes.get(0).markdown;
            }
            payload.addProperty("markdown", value == null ? "" : value);
        }
        return GSON.toJson(payload);
    }

    static String buildSaveToVaultPayload(String courseId, String targetLessonId) {
        JsonObject payload = new JsonObject();
        if (courseId != null && !courseId.trim().isEmpty()) {
            payload.addProperty("course_id", courseId.trim());
        }
        if (targetLessonId != null && !targetLessonId.trim().isEmpty()) {
            payload.addProperty("target_lesson_id", targetLessonId.trim());
        }
        return GSON.toJson(payload);
    }

    static TeoModels.SaveVaultResult parseSaveVaultResponse(String json) {
        JsonObject root = parseObject(json);
        if (root == null) return new TeoModels.SaveVaultResult(null, "");
        JsonArray rawPaths = getNestedArray(root, "vault_paths");
        if (rawPaths == null) rawPaths = getNestedArray(root, "vaultPaths");
        List<String> paths = extractStringArray(rawPaths);
        String message = getString(root, "message");
        return new TeoModels.SaveVaultResult(paths, message);
    }

    static String parseErrorMessage(String json) {
        JsonObject root = parseObject(json);
        if (root == null) return "";
        return firstNonEmpty(getString(root, "error"), getString(root, "detail"));
    }

    static String serializeQueue(List<TeoModels.UploadQueueItem> items) {
        JsonArray array = new JsonArray();
        if (items != null) {
            for (TeoModels.UploadQueueItem item : items) {
                if (item == null) continue;
                JsonObject obj = new JsonObject();
                obj.addProperty("id", nonNull(item.id));
                obj.addProperty("status", nonNull(item.status).isEmpty() ? "pending" : item.status);
                obj.addProperty("attempts", item.attempts);
                obj.addProperty("createdAt", item.createdAt);
                obj.addProperty("error", nonNull(item.error));
                obj.addProperty("course_id", nonNull(item.courseId));
                obj.addProperty("course", nonNull(item.course));
                obj.addProperty("lesson_id", nonNull(item.lessonId));
                obj.addProperty("lesson_title", nonNull(item.lessonTitle));
                obj.addProperty("lesson_date", nonNull(item.lessonDate));
                obj.addProperty("title", nonNull(item.title));
                obj.addProperty("tags", nonNull(item.tags));
                obj.addProperty("user_notes", nonNull(item.userNotes));
                obj.addProperty("model", nonNull(item.model));

                JsonArray filesArr = new JsonArray();
                if (item.files != null) {
                    for (TeoModels.UploadQueueFile f : item.files) {
                        if (f == null) continue;
                        JsonObject fObj = new JsonObject();
                        fObj.addProperty("path", nonNull(f.path));
                        fObj.addProperty("name", nonNull(f.name));
                        fObj.addProperty("mimeType", nonNull(f.mimeType).isEmpty() ? "image/jpeg" : f.mimeType);
                        filesArr.add(fObj);
                    }
                }
                obj.add("files", filesArr);
                array.add(obj);
            }
        }
        return GSON.toJson(array);
    }

    static List<TeoModels.UploadQueueItem> deserializeQueue(String json) {
        List<TeoModels.UploadQueueItem> items = new ArrayList<>();
        JsonArray array = parseArray(json);
        if (array == null) return items;
        for (int i = 0; i < array.size(); i += 1) {
            JsonElement el = array.get(i);
            if (!el.isJsonObject()) continue;
            JsonObject obj = el.getAsJsonObject();
            TeoModels.UploadQueueItem item = new TeoModels.UploadQueueItem();
            item.id = getString(obj, "id");
            item.status = firstNonEmpty(getString(obj, "status"), "pending");
            item.attempts = getInt(obj, "attempts", 0);
            item.createdAt = getLong(obj, "createdAt", 0L);
            item.error = getString(obj, "error");
            item.courseId = firstNonEmpty(getString(obj, "course_id"), getString(obj, "courseId"));
            item.course = getString(obj, "course");
            item.lessonId = firstNonEmpty(getString(obj, "lesson_id"), getString(obj, "lessonId"));
            item.lessonTitle = firstNonEmpty(getString(obj, "lesson_title"), getString(obj, "lessonTitle"));
            item.lessonDate = getString(obj, "lesson_date");
            item.title = getString(obj, "title");
            item.tags = getString(obj, "tags");
            item.userNotes = getString(obj, "user_notes");
            item.model = getString(obj, "model");

            JsonArray filesArr = getArray(obj, "files");
            if (filesArr != null) {
                for (int j = 0; j < filesArr.size(); j += 1) {
                    JsonElement fEl = filesArr.get(j);
                    if (!fEl.isJsonObject()) continue;
                    JsonObject fObj = fEl.getAsJsonObject();
                    item.files.add(new TeoModels.UploadQueueFile(
                        getString(fObj, "path"),
                        getString(fObj, "name"),
                        firstNonEmpty(getString(fObj, "mimeType"), "image/jpeg")
                    ));
                }
            }
            items.add(item);
        }
        return items;
    }

    static Map<String, String> buildMultipartFields(TeoModels.UploadQueueItem item) {
        Map<String, String> fields = new LinkedHashMap<>();
        if (item == null) return fields;
        if (!nonNull(item.courseId).trim().isEmpty()) {
            fields.put("course_id", item.courseId.trim());
        }
        if (!nonNull(item.course).trim().isEmpty()) {
            fields.put("course", item.course.trim());
        }
        if (!nonNull(item.lessonId).trim().isEmpty()) {
            fields.put("lesson_id", item.lessonId.trim());
        }
        fields.put("lesson_date", nonNull(item.lessonDate));
        fields.put("title", nonNull(item.title));
        fields.put("tags", nonNull(item.tags));
        fields.put("user_notes", nonNull(item.userNotes));
        if (!nonNull(item.model).trim().isEmpty()) {
            fields.put("model", item.model.trim());
        }
        return fields;
    }

    static String serializeStringList(List<String> values) {
        JsonArray array = new JsonArray();
        if (values != null) {
            for (String value : values) {
                if (value != null && !value.trim().isEmpty()) {
                    array.add(value.trim());
                }
            }
        }
        return GSON.toJson(array);
    }

    static List<String> deserializeStringList(String json) {
        return extractStringArray(parseArray(json));
    }

    static List<TeoModels.AiModelItem> parseModelsResponse(String json) {
        List<TeoModels.AiModelItem> models = new ArrayList<>();
        JsonObject root = parseObject(json);
        if (root == null) return models;
        JsonArray arr = getArray(root, "models");
        if (arr == null) return models;
        for (int i = 0; i < arr.size(); i += 1) {
            JsonElement el = arr.get(i);
            if (!el.isJsonObject()) continue;
            JsonObject obj = el.getAsJsonObject();
            String id = getString(obj, "id");
            if (id.isEmpty()) continue;
            String label = firstNonEmpty(getString(obj, "label"), id);
            models.add(new TeoModels.AiModelItem(id, label));
        }
        return models;
    }

    static String serializeModels(List<TeoModels.AiModelItem> models) {
        JsonArray arr = new JsonArray();
        if (models != null) {
            for (TeoModels.AiModelItem m : models) {
                if (m == null || m.isServerDefault()) continue;
                JsonObject obj = new JsonObject();
                obj.addProperty("id", m.id);
                obj.addProperty("label", m.label);
                arr.add(obj);
            }
        }
        return GSON.toJson(arr);
    }

    static List<TeoModels.AiModelItem> deserializeModels(String json) {
        List<TeoModels.AiModelItem> models = new ArrayList<>();
        JsonArray arr = parseArray(json);
        if (arr == null) return models;
        for (int i = 0; i < arr.size(); i += 1) {
            JsonElement el = arr.get(i);
            if (!el.isJsonObject()) continue;
            JsonObject obj = el.getAsJsonObject();
            String id = getString(obj, "id");
            if (id.isEmpty()) continue;
            models.add(new TeoModels.AiModelItem(id, firstNonEmpty(getString(obj, "label"), id)));
        }
        return models;
    }

    static String parseVisionModelSetting(String json) {
        JsonObject root = parseObject(json);
        if (root == null) return "";
        JsonObject settings = getObject(root, "settings");
        if (settings == null) settings = root;
        return getString(settings, "vision_model");
    }

    static String buildVisionModelSettingPayload(String modelId) {
        JsonObject payload = new JsonObject();
        payload.addProperty("vision_model", modelId == null ? "" : modelId.trim());
        return GSON.toJson(payload);
    }

    static TeoModels.QuotaSummary parseQuotaResponse(String json) {
        JsonObject root = parseObject(json);
        if (root == null) {
            return new TeoModels.QuotaSummary(false, "", "", null);
        }
        boolean available = getBoolean(root, "available", false);
        String planTier = getString(root, "plan_tier");
        String error = getString(root, "error");
        List<TeoModels.QuotaPoolItem> pools = new ArrayList<>();
        JsonArray poolsArr = getArray(root, "pools");
        if (poolsArr != null) {
            for (int i = 0; i < poolsArr.size(); i += 1) {
                JsonElement el = poolsArr.get(i);
                if (!el.isJsonObject()) continue;
                JsonObject pObj = el.getAsJsonObject();
                String pid = getString(pObj, "id");
                String plabel = firstNonEmpty(getString(pObj, "label"), pid);
                List<TeoModels.QuotaWindowItem> windows = new ArrayList<>();
                JsonArray winArr = getArray(pObj, "windows");
                if (winArr != null) {
                    for (int j = 0; j < winArr.size(); j += 1) {
                        JsonElement wEl = winArr.get(j);
                        if (!wEl.isJsonObject()) continue;
                        JsonObject wObj = wEl.getAsJsonObject();
                        float pct = hasNonNull(wObj, "remaining_pct") ? wObj.get("remaining_pct").getAsFloat() : 0f;
                        windows.add(new TeoModels.QuotaWindowItem(
                            getString(wObj, "window"),
                            firstNonEmpty(getString(wObj, "label"), getString(wObj, "window")),
                            pct,
                            getInt(wObj, "reset_in_seconds", 0)
                        ));
                    }
                }
                pools.add(new TeoModels.QuotaPoolItem(pid, plabel, windows));
            }
        }
        return new TeoModels.QuotaSummary(available, planTier, error, pools);
    }

    private static JsonObject parseObject(String json) {
        if (json == null || json.trim().isEmpty()) return null;
        try {
            JsonElement element = JsonParser.parseString(json);
            return element.isJsonObject() ? element.getAsJsonObject() : null;
        } catch (Exception ignored) {
            return null;
        }
    }

    private static JsonArray parseArray(String json) {
        if (json == null || json.trim().isEmpty()) return null;
        try {
            JsonElement element = JsonParser.parseString(json);
            return element.isJsonArray() ? element.getAsJsonArray() : null;
        } catch (Exception ignored) {
            return null;
        }
    }

    private static boolean hasNonNull(JsonObject obj, String key) {
        return obj != null && obj.has(key) && !obj.get(key).isJsonNull();
    }

    private static String getString(JsonObject obj, String key) {
        if (!hasNonNull(obj, key)) return "";
        JsonElement el = obj.get(key);
        if (!el.isJsonPrimitive()) return "";
        String value = el.getAsString();
        return "null".equals(value) ? "" : value;
    }

    private static boolean getBoolean(JsonObject obj, String key, boolean fallback) {
        if (!hasNonNull(obj, key)) return fallback;
        try {
            return obj.get(key).getAsBoolean();
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private static int getInt(JsonObject obj, String key, int fallback) {
        if (!hasNonNull(obj, key)) return fallback;
        try {
            return obj.get(key).getAsInt();
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private static long getLong(JsonObject obj, String key, long fallback) {
        if (!hasNonNull(obj, key)) return fallback;
        try {
            return obj.get(key).getAsLong();
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private static JsonObject getObject(JsonObject obj, String key) {
        if (!hasNonNull(obj, key)) return null;
        JsonElement el = obj.get(key);
        return el.isJsonObject() ? el.getAsJsonObject() : null;
    }

    private static JsonArray getArray(JsonObject obj, String key) {
        if (!hasNonNull(obj, key)) return null;
        JsonElement el = obj.get(key);
        return el.isJsonArray() ? el.getAsJsonArray() : null;
    }

    private static JsonObject getNestedObject(JsonObject obj, String key) {
        if (!hasNonNull(obj, key)) return null;
        JsonElement el = obj.get(key);
        if (el.isJsonObject()) return el.getAsJsonObject();
        if (el.isJsonPrimitive() && el.getAsJsonPrimitive().isString()) {
            return parseObject(el.getAsString());
        }
        return null;
    }

    private static JsonArray getNestedArray(JsonObject obj, String key) {
        if (!hasNonNull(obj, key)) return null;
        JsonElement el = obj.get(key);
        if (el.isJsonArray()) return el.getAsJsonArray();
        if (el.isJsonPrimitive() && el.getAsJsonPrimitive().isString()) {
            return parseArray(el.getAsString());
        }
        return null;
    }

    private static List<String> extractStringArray(JsonArray array) {
        List<String> result = new ArrayList<>();
        if (array == null) return result;
        for (int i = 0; i < array.size(); i += 1) {
            JsonElement el = array.get(i);
            if (el == null || el.isJsonNull()) continue;
            if (el.isJsonPrimitive()) {
                String value = el.getAsString().trim();
                if (!value.isEmpty()) result.add(value);
            }
        }
        return result;
    }

    private static String firstNonEmpty(String... values) {
        for (String value : values) {
            if (value != null && !value.trim().isEmpty()) return value.trim();
        }
        return "";
    }

    private static String nonNull(String value) {
        return value == null ? "" : value;
    }
}

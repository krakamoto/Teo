package it.teo.mobile;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

final class TeoModels {
    static final String COURSE_PLACEHOLDER = "— Seleziona un corso —";
    static final String AUTO_NEW_LESSON_LABEL = "Nuova lezione (automatica)";

    private TeoModels() {
    }

    static final class CourseItem {
        final String id;
        final String name;
        final String obsidianFolder;
        final int totalLessons;

        CourseItem(String id, String name, String obsidianFolder, int totalLessons) {
            this.id = id == null ? "" : id.trim();
            this.name = name == null ? "" : name.trim();
            this.obsidianFolder = obsidianFolder == null ? "" : obsidianFolder.trim();
            this.totalLessons = Math.max(0, totalLessons);
        }

        static CourseItem placeholder() {
            return new CourseItem("", COURSE_PLACEHOLDER, "", 0);
        }

        boolean isPlaceholder() {
            return id.isEmpty() && COURSE_PLACEHOLDER.equals(name);
        }

        @Override
        public String toString() {
            return name;
        }
    }

    static final class LessonItem {
        final String id;
        final int position;
        final String numberPrefix;
        final String title;

        LessonItem(String id, int position, String numberPrefix, String title) {
            this.id = id == null ? "" : id.trim();
            this.position = Math.max(0, position);
            this.numberPrefix = numberPrefix == null ? "" : numberPrefix.trim();
            this.title = title == null ? "" : title.trim();
        }

        static LessonItem automaticNew() {
            return new LessonItem("", 0, "", AUTO_NEW_LESSON_LABEL);
        }

        boolean isAutomaticNew() {
            return id.isEmpty();
        }

        String displayLabel() {
            if (id.isEmpty()) {
                return AUTO_NEW_LESSON_LABEL;
            }
            if (!numberPrefix.isEmpty() && !title.isEmpty()) {
                return numberPrefix + " — " + title;
            }
            if (!numberPrefix.isEmpty()) {
                return numberPrefix;
            }
            if (position > 0 && !title.isEmpty()) {
                return position + ". " + title;
            }
            return title.isEmpty() ? id : title;
        }

        @Override
        public String toString() {
            return displayLabel();
        }
    }

    static final class HealthStatus {
        final boolean ok;
        final String status;
        final String visionModel;
        final String version;

        HealthStatus(boolean ok, String status, String visionModel, String version) {
            this.ok = ok;
            this.status = status == null ? "" : status.trim();
            this.visionModel = visionModel == null ? "" : visionModel.trim();
            this.version = version == null ? "" : version.trim();
        }

        boolean isHealthy() {
            return ok || "ok".equalsIgnoreCase(status);
        }
    }

    static final class AuthStatus {
        final boolean passwordRequired;
        final boolean authenticated;
        final boolean isLocalhost;

        AuthStatus(boolean passwordRequired, boolean authenticated, boolean isLocalhost) {
            this.passwordRequired = passwordRequired;
            this.authenticated = authenticated;
            this.isLocalhost = isLocalhost;
        }
    }

    static final class JobNote {
        final String title;
        final String summary;
        final String markdown;

        JobNote(String title, String summary, String markdown) {
            this.title = title == null ? "" : title;
            this.summary = summary == null ? "" : summary;
            this.markdown = markdown == null ? "" : markdown;
        }
    }

    static final class JobLink {
        final String target;
        final boolean exists;

        JobLink(String target, boolean exists) {
            this.target = target == null ? "" : target;
            this.exists = exists;
        }
    }

    static final class JobSummary {
        final String id;
        final String status;
        final String title;
        final String courseName;
        final String lessonDate;
        final int noteCount;
        final String error;
        final String targetLessonId;

        JobSummary(
            String id,
            String status,
            String title,
            String courseName,
            String lessonDate,
            int noteCount,
            String error,
            String targetLessonId
        ) {
            this.id = id == null ? "" : id;
            this.status = status == null || status.isEmpty() ? "uploaded" : status;
            this.title = title == null ? "" : title;
            this.courseName = courseName == null ? "" : courseName;
            this.lessonDate = lessonDate == null ? "" : lessonDate;
            this.noteCount = Math.max(1, noteCount);
            this.error = error == null ? "" : error;
            this.targetLessonId = targetLessonId == null ? "" : targetLessonId;
        }
    }

    static final class JobDetail {
        final String id;
        final String status;
        final String title;
        final String courseId;
        final String courseName;
        final String lessonDate;
        final String targetLessonId;
        final String error;
        final String markdown;
        final List<JobNote> notes;
        final List<String> warnings;
        final List<JobLink> links;
        final int figureCount;
        final List<String> vaultPaths;
        final String aiUsageSummary;
        final String imageSummary;
        final String pdfSummary;

        JobDetail(
            String id,
            String status,
            String title,
            String courseId,
            String courseName,
            String lessonDate,
            String targetLessonId,
            String error,
            String markdown,
            List<JobNote> notes,
            List<String> warnings,
            List<JobLink> links,
            int figureCount,
            List<String> vaultPaths,
            String aiUsageSummary,
            String imageSummary,
            String pdfSummary
        ) {
            this.id = id == null ? "" : id;
            this.status = status == null ? "" : status;
            this.title = title == null ? "" : title;
            this.courseId = courseId == null ? "" : courseId;
            this.courseName = courseName == null ? "" : courseName;
            this.lessonDate = lessonDate == null ? "" : lessonDate;
            this.targetLessonId = targetLessonId == null ? "" : targetLessonId;
            this.error = error == null ? "" : error;
            this.markdown = markdown == null ? "" : markdown;
            this.notes = notes == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList<>(notes));
            this.warnings = warnings == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList<>(warnings));
            this.links = links == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList<>(links));
            this.figureCount = Math.max(0, figureCount);
            this.vaultPaths = vaultPaths == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList<>(vaultPaths));
            this.aiUsageSummary = aiUsageSummary == null ? "" : aiUsageSummary;
            this.imageSummary = imageSummary == null ? "" : imageSummary;
            this.pdfSummary = pdfSummary == null ? "" : pdfSummary;
        }
    }

    static final class SaveVaultResult {
        final List<String> vaultPaths;
        final String message;

        SaveVaultResult(List<String> vaultPaths, String message) {
            this.vaultPaths = vaultPaths == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList<>(vaultPaths));
            this.message = message == null ? "" : message;
        }
    }

    static final class UploadQueueFile {
        String path;
        String name;
        String mimeType;

        UploadQueueFile() {
            this.path = "";
            this.name = "";
            this.mimeType = "image/jpeg";
        }

        UploadQueueFile(String path, String name, String mimeType) {
            this.path = path == null ? "" : path;
            this.name = name == null ? "" : name;
            this.mimeType = mimeType == null || mimeType.isEmpty() ? "image/jpeg" : mimeType;
        }
    }

    static final class UploadQueueItem {
        String id = "";
        String status = "pending";
        int attempts = 0;
        long createdAt = 0L;
        String error = "";
        String courseId = "";
        String course = "";
        String lessonId = "";
        String lessonTitle = "";
        String lessonDate = "";
        String title = "";
        String tags = "";
        String userNotes = "";
        String model = "";
        List<UploadQueueFile> files = new ArrayList<>();
    }

    static final class AiModelItem {
        final String id;
        final String label;

        AiModelItem(String id, String label) {
            this.id = id == null ? "" : id.trim();
            this.label = label == null || label.trim().isEmpty() ? this.id : label.trim();
        }

        static AiModelItem serverDefault(String defaultLabel) {
            String suffix = defaultLabel == null || defaultLabel.trim().isEmpty() ? "" : " (" + defaultLabel.trim() + ")";
            return new AiModelItem("", "Predefinito del server" + suffix);
        }

        boolean isServerDefault() {
            return id.isEmpty();
        }

        @Override
        public String toString() {
            return label;
        }
    }

    static final class QuotaWindowItem {
        final String window;
        final String label;
        final float remainingPct;
        final int resetInSeconds;

        QuotaWindowItem(String window, String label, float remainingPct, int resetInSeconds) {
            this.window = window == null ? "" : window;
            this.label = label == null ? "" : label;
            this.remainingPct = Math.max(0f, Math.min(100f, remainingPct));
            this.resetInSeconds = Math.max(0, resetInSeconds);
        }
    }

    static final class QuotaPoolItem {
        final String id;
        final String label;
        final List<QuotaWindowItem> windows;

        QuotaPoolItem(String id, String label, List<QuotaWindowItem> windows) {
            this.id = id == null ? "" : id;
            this.label = label == null ? "" : label;
            this.windows = windows == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList<>(windows));
        }
    }

    static final class QuotaSummary {
        final boolean available;
        final String planTier;
        final String error;
        final List<QuotaPoolItem> pools;

        QuotaSummary(boolean available, String planTier, String error, List<QuotaPoolItem> pools) {
            this.available = available;
            this.planTier = planTier == null ? "" : planTier;
            this.error = error == null ? "" : error;
            this.pools = pools == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList<>(pools));
        }
    }
}

package it.teo.mobile;

import android.content.Context;
import android.content.SharedPreferences;

import java.io.File;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.UUID;

final class UploadQueueStore {
    static final String ACTION_QUEUE_UPDATED = "it.teo.mobile.QUEUE_UPDATED";
    private static final String PREFS = "teo";
    private static final String KEY_QUEUE = "upload_queue_json";

    private UploadQueueStore() {
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static synchronized List<TeoModels.UploadQueueItem> readItems(Context context) {
        return TeoJsonParser.deserializeQueue(prefs(context).getString(KEY_QUEUE, "[]"));
    }

    private static synchronized void writeItems(Context context, List<TeoModels.UploadQueueItem> queue) {
        prefs(context).edit().putString(KEY_QUEUE, TeoJsonParser.serializeQueue(queue)).apply();
    }

    static synchronized String enqueue(Context context, TeoModels.UploadQueueItem item) {
        if (item == null) {
            throw new IllegalStateException("Impossibile accodare il caricamento.");
        }
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        String id = UUID.randomUUID().toString();
        item.id = id;
        item.status = "pending";
        item.attempts = 0;
        item.createdAt = System.currentTimeMillis();
        queue.add(item);
        writeItems(context, queue);
        return id;
    }

    static synchronized TeoModels.UploadQueueItem claimNext(Context context) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        for (TeoModels.UploadQueueItem item : queue) {
            if ("pending".equals(item.status)) {
                item.status = "uploading";
                writeItems(context, queue);
                return item;
            }
        }
        return null;
    }

    static synchronized void markPending(Context context, String id, String error) {
        update(context, id, item -> {
            item.status = "pending";
            item.error = error == null ? "" : error;
            item.attempts += 1;
        });
    }

    static synchronized void markFailed(Context context, String id, String error) {
        update(context, id, item -> {
            item.status = "failed";
            item.error = error == null ? "" : error;
            item.attempts += 1;
        });
    }

    static synchronized void remove(Context context, String id) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        Iterator<TeoModels.UploadQueueItem> it = queue.iterator();
        while (it.hasNext()) {
            TeoModels.UploadQueueItem item = it.next();
            if (id != null && id.equals(item.id)) {
                it.remove();
            }
        }
        writeItems(context, queue);
    }

    static synchronized void requeueUploading(Context context) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        for (TeoModels.UploadQueueItem item : queue) {
            if ("uploading".equals(item.status)) {
                item.status = "pending";
            }
        }
        writeItems(context, queue);
    }

    static synchronized void retryItem(Context context, String id) {
        update(context, id, item -> {
            item.status = "pending";
            item.error = "";
        });
    }

    static synchronized void deleteItem(Context context, String id) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        Iterator<TeoModels.UploadQueueItem> it = queue.iterator();
        while (it.hasNext()) {
            TeoModels.UploadQueueItem item = it.next();
            if (id != null && id.equals(item.id)) {
                deleteLocalFiles(item);
                it.remove();
            }
        }
        writeItems(context, queue);
    }

    static synchronized void retryFailed(Context context) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        for (TeoModels.UploadQueueItem item : queue) {
            if ("failed".equals(item.status)) {
                item.status = "pending";
                item.error = "";
            }
        }
        writeItems(context, queue);
    }

    static synchronized int pendingCount(Context context) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        int count = 0;
        for (TeoModels.UploadQueueItem item : queue) {
            if ("pending".equals(item.status) || "uploading".equals(item.status)) count += 1;
        }
        return count;
    }

    static synchronized int failedCount(Context context) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        int count = 0;
        for (TeoModels.UploadQueueItem item : queue) {
            if ("failed".equals(item.status)) count += 1;
        }
        return count;
    }

    static synchronized String lastError(Context context) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        for (int i = queue.size() - 1; i >= 0; i -= 1) {
            TeoModels.UploadQueueItem item = queue.get(i);
            if ("failed".equals(item.status) && item.error != null && !item.error.isEmpty()) {
                return item.error;
            }
        }
        return "";
    }

    static synchronized void deleteLocalFiles(TeoModels.UploadQueueItem item) {
        if (item == null || item.files == null) return;
        for (TeoModels.UploadQueueFile file : item.files) {
            if (file == null || file.path == null || file.path.isEmpty()) continue;
            File local = new File(file.path);
            if (local.exists()) local.delete();
            File parent = local.getParentFile();
            if (parent != null && parent.isDirectory()) {
                String[] remaining = parent.list();
                if (remaining != null && remaining.length == 0) parent.delete();
            }
        }
    }

    static synchronized List<File> queuedFiles(Context context) {
        List<File> files = new ArrayList<>();
        for (TeoModels.UploadQueueItem item : readItems(context)) {
            if (item.files == null) continue;
            for (TeoModels.UploadQueueFile file : item.files) {
                if (file != null && file.path != null && !file.path.isEmpty()) {
                    files.add(new File(file.path));
                }
            }
        }
        return files;
    }

    private static void update(Context context, String id, ItemUpdater updater) {
        List<TeoModels.UploadQueueItem> queue = readItems(context);
        for (TeoModels.UploadQueueItem item : queue) {
            if (id != null && id.equals(item.id)) {
                updater.update(item);
                break;
            }
        }
        writeItems(context, queue);
    }

    private interface ItemUpdater {
        void update(TeoModels.UploadQueueItem item);
    }
}

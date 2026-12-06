package it.teo.mobile;

import android.app.job.JobParameters;
import android.app.job.JobService;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;

import java.io.File;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class UploadJobService extends JobService {
    private static final String PREFS = "teo";
    private static final String DEFAULT_SERVER_URL = "http://10.0.2.2:8765";

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private volatile boolean running;
    private volatile boolean cancelled;

    @Override
    public boolean onStartJob(JobParameters params) {
        if (running) {
            jobFinished(params, false);
            return false;
        }
        SharedPreferences networkPrefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String serverUrl = networkPrefs.getString("server_url", DEFAULT_SERVER_URL);
        if (!TrustedNetworkManager.canContactServer(getApplicationContext(), serverUrl)) {
            notifyQueueChanged();
            jobFinished(params, false);
            return false;
        }
        running = true;
        cancelled = false;
        UploadQueueStore.requeueUploading(getApplicationContext());
        executor.execute(() -> {
            boolean reschedule = false;
            boolean hardFailure = false;
            try {
                while (!cancelled) {
                    TeoModels.UploadQueueItem item = UploadQueueStore.claimNext(getApplicationContext());
                    if (item == null) break;
                    try {
                        ApiResponse response = uploadItem(item);
                        if (response.code == 401) {
                            UploadQueueStore.markFailed(getApplicationContext(), item.id, "Sessione scaduta: accedi di nuovo nell'app.");
                            hardFailure = true;
                            break;
                        }
                        if (!response.isOk()) {
                            String message = response.errorMessage();
                            if (response.code >= 500 || response.code == 429) {
                                UploadQueueStore.markPending(getApplicationContext(), item.id, message);
                                reschedule = true;
                                break;
                            } else {
                                UploadQueueStore.markFailed(getApplicationContext(), item.id, message);
                                notifyQueueChanged();
                                continue;
                            }
                        }
                        UploadQueueStore.remove(getApplicationContext(), item.id);
                        UploadQueueStore.deleteLocalFiles(item);
                        notifyQueueChanged();
                    } catch (java.io.FileNotFoundException error) {
                        UploadQueueStore.markFailed(getApplicationContext(), item.id, safeMessage(error));
                        notifyQueueChanged();
                    } catch (Exception error) {
                        String msg = safeMessage(error);
                        if (msg.startsWith("File locale mancante:") || msg.startsWith("Nessun file")) {
                            UploadQueueStore.markFailed(getApplicationContext(), item.id, msg);
                            notifyQueueChanged();
                            continue;
                        }
                        UploadQueueStore.markPending(getApplicationContext(), item.id, msg);
                        reschedule = true;
                        break;
                    }
                }
            } finally {
                if (cancelled || (!hardFailure && UploadQueueStore.pendingCount(getApplicationContext()) > 0 && !reschedule)) {
                    reschedule = true;
                }
                notifyQueueChanged();
                running = false;
                jobFinished(params, reschedule);
            }
        });
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        cancelled = true;
        return true;
    }

    private ApiResponse uploadItem(TeoModels.UploadQueueItem item) throws Exception {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        ApiClient api = new ApiClient(prefs.getString("server_url", DEFAULT_SERVER_URL));
        api.setCookie(prefs.getString("session_cookie", ""));
        api.setCertificatePin(prefs.getString("server_cert_pin", ""));

        Map<String, String> fields = TeoJsonParser.buildMultipartFields(item);
        if (item.files == null || item.files.isEmpty()) throw new IOException("Nessun file nella coda.");
        List<UploadPart> parts = new ArrayList<>();
        for (TeoModels.UploadQueueFile file : item.files) {
            if (file == null || file.path == null || file.path.isEmpty()) continue;
            File local = new File(file.path);
            if (!local.exists()) throw new IOException("File locale mancante: " + local.getName());
            String mimeType = file.mimeType == null || file.mimeType.isEmpty() ? "image/jpeg" : file.mimeType;
            String fileName = file.name == null || file.name.isEmpty() ? local.getName() : file.name;
            parts.add(new UploadPart(Uri.fromFile(local), mimeType, fileName));
        }
        if (parts.isEmpty()) throw new IOException("Nessun file valido nella coda.");
        return api.upload("/api/uploads", getContentResolver(), fields, parts);
    }

    private void notifyQueueChanged() {
        Intent intent = new Intent(UploadQueueStore.ACTION_QUEUE_UPDATED);
        intent.setPackage(getPackageName());
        sendBroadcast(intent);
    }

    private String safeMessage(Exception error) {
        String message = error.getMessage();
        return message == null || message.trim().isEmpty() ? "Errore di rete." : message;
    }
}

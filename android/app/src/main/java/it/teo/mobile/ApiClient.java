package it.teo.mobile;

import android.content.ContentResolver;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;

import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;

final class ApiResponse {
    final int code;
    final String body;
    final String setCookie;

    ApiResponse(int code, String body, String setCookie) {
        this.code = code;
        this.body = body;
        this.setCookie = setCookie;
    }

    boolean isOk() {
        return code >= 200 && code < 300;
    }

    String errorMessage() {
        String error = TeoJsonParser.parseErrorMessage(body);
        if (!error.isEmpty()) return error;
        if (body == null || body.trim().isEmpty()) return "Errore HTTP " + code;
        return body.length() > 400 ? body.substring(0, 400) : body;
    }
}

final class UploadPart {
    final Uri uri;
    final String mimeType;
    final String fileName;

    UploadPart(Uri uri, String mimeType, String fileName) {
        this.uri = uri;
        this.mimeType = mimeType;
        this.fileName = fileName;
    }
}

final class ApiClient {
    static final String SESSION_COOKIE_NAME = "teo_session";

    private static final int MAX_RESPONSE_BYTES = 16 * 1024 * 1024;
    private volatile String baseUrl;
    private volatile String cookie = "";
    private volatile String certificatePin = "";

    ApiClient(String baseUrl) {
        setBaseUrl(baseUrl);
    }

    void setBaseUrl(String baseUrl) {
        this.baseUrl = HttpHeaderUtils.normalizeBaseUrl(baseUrl);
    }

    String getBaseUrl() {
        return baseUrl;
    }

    void setCookie(String cookie) {
        this.cookie = cookie == null ? "" : cookie;
    }

    String getCookie() {
        return cookie;
    }

    void clearCookie() {
        cookie = "";
    }

    void setCertificatePin(String certificatePin) {
        this.certificatePin = normalizePin(certificatePin);
    }

    String getCertificatePin() {
        return certificatePin;
    }

    ApiResponse get(String path) throws IOException {
        return request("GET", path, null, null);
    }

    ApiResponse postJson(String path, String json) throws IOException {
        return request("POST", path, json.getBytes(StandardCharsets.UTF_8), "application/json; charset=utf-8");
    }

    ApiResponse putJson(String path, String json) throws IOException {
        return request("PUT", path, json.getBytes(StandardCharsets.UTF_8), "application/json; charset=utf-8");
    }

    ApiResponse delete(String path) throws IOException {
        return request("DELETE", path, null, null);
    }

    ApiResponse upload(String path, ContentResolver resolver, Map<String, String> fields, List<UploadPart> files) throws IOException {
        String boundary = "----TeoBoundary" + System.currentTimeMillis();
        HttpURLConnection connection = open("POST", path);
        try {
            connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary);
            connection.setDoOutput(true);
            connection.setChunkedStreamingMode(0);

            List<HttpHeaderUtils.MultipartPartData> parts = new ArrayList<>();
            for (UploadPart file : files) {
                parts.add(new HttpHeaderUtils.MultipartPartData(
                    file.fileName,
                    file.mimeType,
                    () -> resolver.openInputStream(file.uri)
                ));
            }

            try (DataOutputStream output = new DataOutputStream(connection.getOutputStream())) {
                HttpHeaderUtils.writeMultipartBody(output, boundary, fields, parts);
            }

            return readResponse(connection);
        } finally {
            connection.disconnect();
        }
    }

    private HttpURLConnection open(String method, String path) throws IOException {
        String cleanPath = path.startsWith("/") ? path : "/" + path;
        HttpURLConnection connection = (HttpURLConnection) new URL(baseUrl + cleanPath).openConnection();
        connection.setRequestMethod(method);
        connection.setConnectTimeout(15000);
        connection.setReadTimeout(180000);
        connection.setRequestProperty("Accept", "application/json");
        connection.setRequestProperty("User-Agent", "Teo-Android/1.0");
        if (!cookie.isEmpty()) connection.setRequestProperty("Cookie", cookie);
        if (connection instanceof HttpsURLConnection && !certificatePin.isEmpty()) {
            applyCertificatePin((HttpsURLConnection) connection, certificatePin);
        }
        return connection;
    }

    private static void applyCertificatePin(HttpsURLConnection connection, String expectedPin) throws IOException {
        try {
            TrustManagerFactory factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            factory.init((java.security.KeyStore) null);
            X509TrustManager defaultTrustManager = null;
            for (TrustManager manager : factory.getTrustManagers()) {
                if (manager instanceof X509TrustManager) {
                    defaultTrustManager = (X509TrustManager) manager;
                    break;
                }
            }
            if (defaultTrustManager == null) throw new IOException("Trust manager TLS non disponibile.");
            final X509TrustManager delegate = defaultTrustManager;
            X509TrustManager pinnedManager = new X509TrustManager() {
                @Override
                public void checkClientTrusted(X509Certificate[] chain, String authType) throws java.security.cert.CertificateException {
                    delegate.checkClientTrusted(chain, authType);
                }

                @Override
                public void checkServerTrusted(X509Certificate[] chain, String authType) throws java.security.cert.CertificateException {
                    delegate.checkServerTrusted(chain, authType);
                    if (chain == null || chain.length == 0) throw new java.security.cert.CertificateException("Certificato server assente.");
                    try {
                        MessageDigest digest = MessageDigest.getInstance("SHA-256");
                        byte[] hash = digest.digest(chain[0].getEncoded());
                        StringBuilder hex = new StringBuilder();
                        for (byte value : hash) hex.append(String.format("%02x", value));
                        if (!expectedPin.equalsIgnoreCase(hex.toString())) {
                            throw new java.security.cert.CertificateException("Certificate pin non valido.");
                        }
                    } catch (java.security.NoSuchAlgorithmException error) {
                        throw new java.security.cert.CertificateException(error);
                    }
                }

                @Override
                public X509Certificate[] getAcceptedIssuers() {
                    return delegate.getAcceptedIssuers();
                }
            };
            SSLContext context = SSLContext.getInstance("TLS");
            context.init(null, new TrustManager[]{pinnedManager}, new SecureRandom());
            connection.setSSLSocketFactory(context.getSocketFactory());
        } catch (Exception error) {
            throw new IOException("Impossibile applicare il certificate pin: " + error.getMessage(), error);
        }
    }

    private static String normalizePin(String value) {
        return String.valueOf(value == null ? "" : value).replaceAll("[^0-9A-Fa-f]", "").toLowerCase(java.util.Locale.ROOT);
    }

    private ApiResponse request(String method, String path, byte[] body, String contentType) throws IOException {
        HttpURLConnection connection = open(method, path);
        try {
            if (body != null) {
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", contentType);
                connection.setFixedLengthStreamingMode(body.length);
                try (DataOutputStream output = new DataOutputStream(connection.getOutputStream())) {
                    output.write(body);
                }
            }
            return readResponse(connection);
        } finally {
            connection.disconnect();
        }
    }

    private ApiResponse readResponse(HttpURLConnection connection) throws IOException {
        try {
            int code = connection.getResponseCode();
            InputStream stream = code >= 400 ? connection.getErrorStream() : connection.getInputStream();
            String body = stream == null ? "" : readAll(stream);
            String setCookie = connection.getHeaderField("Set-Cookie");
            cookie = HttpHeaderUtils.resolveSessionCookie(cookie, connection.getHeaderFields(), SESSION_COOKIE_NAME);
            return new ApiResponse(code, body, setCookie);
        } finally {
            connection.disconnect();
        }
    }

    private static String readAll(InputStream input) throws IOException {
        try (InputStream stream = input; ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int total = 0;
            int read;
            while ((read = stream.read(buffer)) != -1) {
                total += read;
                if (total > MAX_RESPONSE_BYTES) {
                    throw new IOException("Risposta server troppo grande (>16 MB).");
                }
                output.write(buffer, 0, read);
            }
            return output.toString(StandardCharsets.UTF_8.name());
        }
    }

    static String displayName(ContentResolver resolver, Uri uri) {
        try (Cursor cursor = resolver.query(uri, null, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (index >= 0) {
                    String name = cursor.getString(index);
                    if (name != null && !name.isEmpty()) return name;
                }
            }
        } catch (Exception ignored) {
        }
        String last = uri.getLastPathSegment();
        return last == null || last.isEmpty() ? "appunti.jpg" : last;
    }
}

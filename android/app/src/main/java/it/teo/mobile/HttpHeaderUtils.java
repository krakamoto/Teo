package it.teo.mobile;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

final class HttpHeaderUtils {
    private HttpHeaderUtils() {
    }

    interface StreamSupplier {
        InputStream open() throws IOException;
    }

    static final class MultipartPartData {
        final String fileName;
        final String mimeType;
        final StreamSupplier streamSupplier;

        MultipartPartData(String fileName, String mimeType, StreamSupplier streamSupplier) {
            this.fileName = fileName;
            this.mimeType = mimeType;
            this.streamSupplier = streamSupplier;
        }
    }

    static String normalizeBaseUrl(String baseUrl) {
        String value = baseUrl == null ? "" : baseUrl.trim();
        while (value.endsWith("/")) {
            value = value.substring(0, value.length() - 1);
        }
        if (!value.startsWith("http://") && !value.startsWith("https://")) {
            value = "http://" + value;
        }
        return value;
    }

    /**
     * Parses Set-Cookie header values for {@code cookieName}.
     *
     * @return {@code "name=value"} if present and non-empty, {@code ""} if explicitly cleared
     *     (e.g. {@code "teo_session="}), or {@code null} if {@code cookieName} is absent.
     */
    static String extractSessionCookie(List<String> setCookieHeaders, String cookieName) {
        if (setCookieHeaders == null || setCookieHeaders.isEmpty() || cookieName == null || cookieName.isEmpty()) {
            return null;
        }
        String prefix = cookieName + "=";
        String matched = null;
        for (String header : setCookieHeaders) {
            if (header == null || header.trim().isEmpty()) continue;
            String firstSegment = header.split(";", 2)[0].trim();
            if (firstSegment.startsWith(prefix)) {
                matched = firstSegment.equals(prefix) ? "" : firstSegment;
            }
        }
        return matched;
    }

    static String resolveSessionCookie(String currentCookie, Map<String, List<String>> headerFields, String cookieName) {
        String base = currentCookie == null ? "" : currentCookie;
        if (headerFields == null || headerFields.isEmpty()) return base;
        List<String> allSetCookies = new ArrayList<>();
        for (Map.Entry<String, List<String>> entry : headerFields.entrySet()) {
            if (entry.getKey() != null && "set-cookie".equals(entry.getKey().toLowerCase(Locale.ROOT))) {
                if (entry.getValue() != null) allSetCookies.addAll(entry.getValue());
            }
        }
        String extracted = extractSessionCookie(allSetCookies, cookieName);
        return extracted != null ? extracted : base;
    }

    static void writeMultipartBody(
        OutputStream output,
        String boundary,
        Map<String, String> fields,
        List<MultipartPartData> files
    ) throws IOException {
        if (fields != null) {
            for (Map.Entry<String, String> field : fields.entrySet()) {
                writeUtf8(output, "--" + boundary + "\r\n");
                writeUtf8(output, "Content-Disposition: form-data; name=\"" + escapeDisposition(field.getKey()) + "\"\r\n\r\n");
                writeUtf8(output, field.getValue() == null ? "" : field.getValue());
                writeUtf8(output, "\r\n");
            }
        }
        if (files != null) {
            for (MultipartPartData file : files) {
                String safeName = asciiFileName(file.fileName);
                String mimeType = file.mimeType == null || file.mimeType.isEmpty() ? "image/jpeg" : file.mimeType;
                writeUtf8(output, "--" + boundary + "\r\n");
                writeUtf8(output, "Content-Disposition: form-data; name=\"files\"; filename=\"" + safeName + "\"\r\n");
                writeUtf8(output, "Content-Type: " + mimeType + "\r\n\r\n");
                try (InputStream input = file.streamSupplier.open()) {
                    if (input == null) throw new IOException("Impossibile leggere il file selezionato.");
                    byte[] buffer = new byte[8192];
                    int read;
                    while ((read = input.read(buffer)) != -1) {
                        output.write(buffer, 0, read);
                    }
                }
                writeUtf8(output, "\r\n");
            }
        }
        writeUtf8(output, "--" + boundary + "--\r\n");
        output.flush();
    }

    static String escapeDisposition(String value) {
        return value == null ? "" : value.replace("\\", "_").replace("\"", "_").replace("\r", " ").replace("\n", " ");
    }

    static String asciiFileName(String value) {
        String safe = value == null ? "appunti.jpg" : value.replaceAll("[^A-Za-z0-9._-]", "_");
        if (safe.isEmpty()) safe = "appunti.jpg";
        return safe;
    }

    private static void writeUtf8(OutputStream output, String value) throws IOException {
        output.write(value.getBytes(StandardCharsets.UTF_8));
    }
}

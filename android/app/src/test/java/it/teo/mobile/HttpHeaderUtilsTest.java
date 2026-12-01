package it.teo.mobile;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public class HttpHeaderUtilsTest {

    @Test
    public void normalizeBaseUrlHandlesSchemeAndTrailingSlashes() {
        assertEquals("http://10.0.2.2:8765", HttpHeaderUtils.normalizeBaseUrl("10.0.2.2:8765/"));
        assertEquals("http://192.168.1.50:8765", HttpHeaderUtils.normalizeBaseUrl("  http://192.168.1.50:8765/// "));
        assertEquals("https://teo.example.ts.net", HttpHeaderUtils.normalizeBaseUrl("https://teo.example.ts.net/"));
    }

    @Test
    public void extractSessionCookieHandlesTeoSessionAcrossMultipleHeaders() {
        List<String> headers = Arrays.asList(
            "other_cookie=foo; Path=/",
            "legacy_session=legacy123; Path=/",
            "teo_session=signed-token-abc; Path=/; HttpOnly; SameSite=Lax"
        );
        assertEquals("teo_session=signed-token-abc", HttpHeaderUtils.extractSessionCookie(headers, "teo_session"));

        List<String> logoutHeaders = Arrays.asList(
            "other=1; Path=/",
            "teo_session=; Path=/; Max-Age=0"
        );
        assertEquals("", HttpHeaderUtils.extractSessionCookie(logoutHeaders, "teo_session"));

        List<String> unrelatedOnly = Collections.singletonList("unrelated_session=should_ignore; Path=/");
        assertNull(HttpHeaderUtils.extractSessionCookie(unrelatedOnly, "teo_session"));
    }

    @Test
    public void resolveSessionCookiePreservesOrClearsCaseInsensitively() {
        Map<String, List<String>> setMap = new HashMap<>();
        setMap.put("set-cookie", Collections.singletonList("teo_session=token-1; HttpOnly"));
        assertEquals("teo_session=token-1", HttpHeaderUtils.resolveSessionCookie("", setMap, "teo_session"));

        Map<String, List<String>> noCookieMap = new HashMap<>();
        noCookieMap.put("Content-Type", Collections.singletonList("application/json"));
        assertEquals("teo_session=token-1", HttpHeaderUtils.resolveSessionCookie("teo_session=token-1", noCookieMap, "teo_session"));

        Map<String, List<String>> clearMap = new HashMap<>();
        clearMap.put("Set-Cookie", Collections.singletonList("teo_session=; Path=/; Max-Age=0"));
        assertEquals("", HttpHeaderUtils.resolveSessionCookie("teo_session=token-1", clearMap, "teo_session"));
    }

    @Test
    public void writeMultipartBodyEmitsFieldsAndFileParts() throws Exception {
        Map<String, String> fields = new LinkedHashMap<>();
        fields.put("course_id", "c-123");
        fields.put("course", "Analisi 1");
        fields.put("lesson_id", "l-456");
        fields.put("title", "Limiti");

        byte[] fakeJpg = new byte[]{1, 2, 3, 4};
        List<HttpHeaderUtils.MultipartPartData> files = Collections.singletonList(
            new HttpHeaderUtils.MultipartPartData(
                "appunti lezione \"1\".jpg",
                "image/jpeg",
                () -> new ByteArrayInputStream(fakeJpg)
            )
        );

        ByteArrayOutputStream out = new ByteArrayOutputStream();
        HttpHeaderUtils.writeMultipartBody(out, "----TeoBoundaryTest", fields, files);
        String body = out.toString(StandardCharsets.UTF_8.name());

        assertTrue(body.contains("Content-Disposition: form-data; name=\"course_id\"\r\n\r\nc-123\r\n"));
        assertTrue(body.contains("Content-Disposition: form-data; name=\"course\"\r\n\r\nAnalisi 1\r\n"));
        assertTrue(body.contains("Content-Disposition: form-data; name=\"lesson_id\"\r\n\r\nl-456\r\n"));
        assertTrue(body.contains("Content-Disposition: form-data; name=\"files\"; filename=\"appunti_lezione__1_.jpg\"\r\n"));
        assertTrue(body.contains("Content-Type: image/jpeg\r\n\r\n"));
        assertTrue(body.endsWith("------TeoBoundaryTest--\r\n"));
    }
}

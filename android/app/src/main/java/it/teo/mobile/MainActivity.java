package it.teo.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DatePickerDialog;
import android.content.ActivityNotFoundException;
import android.content.BroadcastReceiver;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.provider.Settings;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.io.IOException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity {
    private static final String PREFS = "teo";
    private static final String DEFAULT_SERVER_URL = "http://10.0.2.2:8765";
    private static final String KEY_COURSES_JSON = "teo_courses_json";
    private static final String KEY_SELECTED_COURSE_ID = "selected_course_id";
    private static final String KEY_SELECTED_COURSE_NAME = "selected_course";
    private static final String KEY_HIDDEN_COURSES = "hidden_courses_json";
    private static final String KEY_LESSONS_CACHE_PREFIX = "lessons_cache_";

    private static final int REQUEST_PICK_IMAGES = 4001;
    private static final int REQUEST_PICK_PDF = 4002;
    private static final int MAX_SELECTED_IMAGES = 50;
    private static final int REQUEST_CAMERA = 4004;
    private static final int REQUEST_NETWORK_PERMISSIONS = 4003;
    private static final int TAB_UPLOAD = 0;
    private static final int TAB_QUEUE = 1;
    private static final int TAB_ACTIVITY = 2;
    private static final int TAB_SETTINGS = 3;

    private int PRIMARY;
    private int PRIMARY_DARK;
    private int TEXT;
    private int MUTED;
    private int SUCCESS;
    private int WARNING;
    private int DANGER;
    private int BG;
    private int SURFACE;
    private int SURFACE_ALT;
    private int INPUT_BG;
    private int BORDER;
    private int ON_PRIMARY;

    private final List<UploadPart> selectedFiles = new ArrayList<>();
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler handler = new Handler(Looper.getMainLooper());

    private SharedPreferences prefs;
    private ApiClient api;
    private FrameLayout tabContentFrame;
    private final List<View> tabViews = new ArrayList<>();
    private LinearLayout[] tabItems;
    private ImageView[] tabIcons;
    private TextView[] tabLabels;
    private TextView topStatusView;
    private TextView queueTabLabel;
    private int currentTab = TAB_UPLOAD;
    private Uri cameraOutputUri;

    private EditText serverUrlInput;
    private EditText certPinInput;
    private EditText passwordInput;
    private Spinner courseSpinner;
    private ArrayAdapter<TeoModels.CourseItem> courseAdapter;
    private final List<TeoModels.CourseItem> courses = new ArrayList<>();
    private Spinner lessonSpinner;
    private ArrayAdapter<TeoModels.LessonItem> lessonAdapter;
    private final List<TeoModels.LessonItem> lessons = new ArrayList<>();
    private String activeLessonCourseId = "";

    private EditText dateInput;
    private EditText titleInput;
    private EditText tagsInput;
    private EditText notesInput;
    private LinearLayout loginCard;
    private LinearLayout selectedContainer;
    private LinearLayout historyContainer;
    private TextView historyStatus;
    private TextView uploadStatus;
    private Button uploadButton;
    private ProgressBar uploadProgress;
    private LinearLayout networkPanel;
    private TextView networkStatusView;
    private CheckBox networkCompatibilityCheck;
    private TextView serverTestStatus;
    private Button networkActionButton;
    private AlertDialog activeJobDialog;
    private Button networkManageButton;
    private LinearLayout queuePanel;
    private LinearLayout queueItemsContainer;
    private TextView queueStatusView;
    private ProgressBar queueProgress;
    private Button queueRetryButton;
    private BroadcastReceiver queueReceiver;
    private ConnectivityManager connectivityManager;
    private ConnectivityManager.NetworkCallback networkCallback;
    private boolean passwordRequired;
    private boolean authenticated = true;
    private boolean creatingCameraFile;

    private final Runnable pollRunnable = new Runnable() {
        @Override
        public void run() {
            loadJobs(true);
            handler.postDelayed(this, 6000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String savedTheme = prefs.getString("theme_mode", "system");
        if ("dark".equals(savedTheme)) setTheme(R.style.Theme_Teo_Dark);
        else if ("light".equals(savedTheme)) setTheme(R.style.Theme_Teo_Light);
        super.onCreate(savedInstanceState);
        applyPalette();
        api = new ApiClient(prefs.getString("server_url", DEFAULT_SERVER_URL));
        api.setCookie(prefs.getString("session_cookie", ""));
        api.setCertificatePin(prefs.getString("server_cert_pin", ""));
        UploadQueueStore.requeueUploading(this);
        buildUi();
        loadCourses();
        refreshQueueStatus();
        refreshNetworkStatus();
        UploadScheduler.ensurePeriodic(this);
        checkServerAndAuth();
    }

    @Override
    protected void onResume() {
        super.onResume();
        registerQueueUpdates();
        registerNetworkUpdates();
        refreshQueueStatus();
        refreshNetworkStatus();
        if (serverNetworkAllowed(false) && UploadQueueStore.pendingCount(this) > 0) UploadScheduler.schedule(this);
        handler.removeCallbacks(pollRunnable);
        handler.postDelayed(pollRunnable, 6000);
    }

    @Override
    protected void onPause() {
        handler.removeCallbacks(pollRunnable);
        unregisterQueueUpdates();
        unregisterNetworkUpdates();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (activeJobDialog != null && activeJobDialog.isShowing()) {
            activeJobDialog.dismiss();
        }
        activeJobDialog = null;
        executor.shutdownNow();
        super.onDestroy();
    }

    private void buildUi() {
        LinearLayout appRoot = new LinearLayout(this);
        appRoot.setOrientation(LinearLayout.VERTICAL);
        appRoot.setBackgroundColor(BG);
        appRoot.setFitsSystemWindows(true);

        appRoot.addView(buildTopBar(), new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        tabContentFrame = new FrameLayout(this);
        appRoot.addView(tabContentFrame, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout uploadTab = createTabContent();
        uploadTab.addView(text("Nuova lezione", 26, TEXT, Typeface.BOLD));
        uploadTab.addView(text("Scatta o scegli foto e PDF, controlla l'ordine e mettili in coda. Il caricamento partirà appena il server sarà raggiungibile.", 13, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        uploadTab.addView(uploadCard(), matchTop(dp(14)));

        LinearLayout queueTab = createTabContent();
        queueTab.addView(text("Coda di caricamento", 26, TEXT, Typeface.BOLD));
        queueTab.addView(text("Gestisci i caricamenti locali, riprova quelli falliti o elimina quelli non più necessari.", 13, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        queueTab.addView(queueCard(), matchTop(dp(14)));

        LinearLayout activityTab = createTabContent();
        LinearLayout historyHeader = new LinearLayout(this);
        historyHeader.setOrientation(LinearLayout.HORIZONTAL);
        historyHeader.setGravity(Gravity.CENTER_VERTICAL);
        TextView historyTitle = text("Attività", 26, TEXT, Typeface.BOLD);
        historyHeader.addView(historyTitle, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button refresh = smallButton("Aggiorna");
        refresh.setOnClickListener(view -> loadJobs(false));
        historyHeader.addView(refresh);
        activityTab.addView(historyHeader);
        historyStatus = text("", 12, MUTED, Typeface.NORMAL);
        activityTab.addView(historyStatus, matchTop(dp(6)));
        historyContainer = new LinearLayout(this);
        historyContainer.setOrientation(LinearLayout.VERTICAL);
        activityTab.addView(historyContainer, matchTop(dp(8)));

        LinearLayout settingsTab = createTabContent();
        settingsTab.addView(text("Impostazioni", 26, TEXT, Typeface.BOLD));
        settingsTab.addView(text("Server, sicurezza della rete e accesso.", 13, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        settingsTab.addView(networkCard(), matchTop(dp(14)));
        settingsTab.addView(serverCard(), matchTop(dp(12)));
        settingsTab.addView(tlsCard(), matchTop(dp(12)));
        loginCard = loginCard();
        loginCard.setVisibility(View.GONE);
        settingsTab.addView(loginCard, matchTop(dp(12)));
        settingsTab.addView(themeCard(), matchTop(dp(12)));
        settingsTab.addView(infoCard(), matchTop(dp(12)));

        appRoot.addView(buildBottomNavigation(), new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        setContentView(appRoot);
        selectTab(TAB_UPLOAD);
    }

    private LinearLayout buildTopBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(18), dp(12), dp(10), dp(8));
        bar.setBackgroundColor(BG);

        TextView mark = text("T", 19, ON_PRIMARY, Typeface.BOLD);
        mark.setGravity(Gravity.CENTER);
        GradientDrawable markBg = new GradientDrawable();
        markBg.setColor(PRIMARY);
        markBg.setCornerRadius(dp(13));
        mark.setBackground(markBg);
        bar.addView(mark, new LinearLayout.LayoutParams(dp(42), dp(42)));

        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        titles.setPadding(dp(11), 0, 0, 0);
        TextView title = text("Teo", 20, TEXT, Typeface.BOLD);
        topStatusView = text("Verifica rete…", 11, MUTED, Typeface.NORMAL);
        titles.addView(title);
        titles.addView(topStatusView);
        bar.addView(titles, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        ImageView settings = new ImageView(this);
        settings.setImageResource(R.drawable.ic_settings);
        settings.setColorFilter(TEXT);
        settings.setContentDescription("Apri impostazioni");
        settings.setPadding(dp(10), dp(10), dp(10), dp(10));
        settings.setBackgroundColor(Color.TRANSPARENT);
        settings.setOnClickListener(view -> selectTab(TAB_SETTINGS));
        bar.addView(settings, new LinearLayout.LayoutParams(dp(48), dp(48)));
        return bar;
    }

    private LinearLayout createTabContent() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BG);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(18), dp(12), dp(18), dp(28));
        scroll.addView(content, new ScrollView.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        tabContentFrame.addView(scroll, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        tabViews.add(scroll);
        return content;
    }

    private LinearLayout buildBottomNavigation() {
        LinearLayout nav = new LinearLayout(this);
        nav.setOrientation(LinearLayout.HORIZONTAL);
        nav.setGravity(Gravity.CENTER);
        nav.setPadding(dp(8), dp(5), dp(8), dp(7));
        GradientDrawable background = new GradientDrawable();
        background.setColor(SURFACE);
        background.setStroke(dp(1), BORDER);
        nav.setBackground(background);

        tabItems = new LinearLayout[4];
        tabIcons = new ImageView[4];
        tabLabels = new TextView[4];
        tabItems[0] = addTabItem(nav, R.drawable.ic_upload, "Carica", TAB_UPLOAD);
        tabItems[1] = addTabItem(nav, R.drawable.ic_queue, "Coda", TAB_QUEUE);
        tabItems[2] = addTabItem(nav, R.drawable.ic_activity, "Attività", TAB_ACTIVITY);
        tabItems[3] = addTabItem(nav, R.drawable.ic_settings, "Impostazioni", TAB_SETTINGS);
        queueTabLabel = tabLabels[TAB_QUEUE];
        return nav;
    }

    private LinearLayout addTabItem(LinearLayout parent, int iconRes, String label, int index) {
        LinearLayout item = new LinearLayout(this);
        item.setOrientation(LinearLayout.VERTICAL);
        item.setGravity(Gravity.CENTER);
        item.setPadding(dp(4), dp(7), dp(4), dp(5));
        item.setClickable(true);
        item.setFocusable(true);
        item.setContentDescription(label);
        ImageView icon = new ImageView(this);
        icon.setImageResource(iconRes);
        icon.setColorFilter(MUTED);
        item.addView(icon, new LinearLayout.LayoutParams(dp(23), dp(23)));
        TextView textLabel = text(label, 10, MUTED, Typeface.BOLD);
        textLabel.setGravity(Gravity.CENTER);
        item.addView(textLabel);
        item.setOnClickListener(view -> selectTab(index));
        parent.addView(item, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        tabIcons[index] = icon;
        tabLabels[index] = textLabel;
        return item;
    }

    private void selectTab(int index) {
        if (index < 0 || index >= tabViews.size()) return;
        currentTab = index;
        for (int i = 0; i < tabViews.size(); i += 1) {
            tabViews.get(i).setVisibility(i == index ? View.VISIBLE : View.GONE);
            int color = i == index ? PRIMARY : MUTED;
            if (tabIcons[i] != null) tabIcons[i].setColorFilter(color);
            if (tabLabels[i] != null) tabLabels[i].setTextColor(color);
        }
        if (index == TAB_ACTIVITY) loadJobs(true);
        if (index == TAB_SETTINGS) refreshNetworkStatus();
        if (index == TAB_QUEUE) refreshQueueStatus();
    }

    private boolean isDarkMode() {
        String mode = prefs.getString("theme_mode", "system");
        if ("dark".equals(mode)) return true;
        if ("light".equals(mode)) return false;
        int nightMode = getResources().getConfiguration().uiMode & android.content.res.Configuration.UI_MODE_NIGHT_MASK;
        return nightMode == android.content.res.Configuration.UI_MODE_NIGHT_YES;
    }

    private void applyPalette() {
        if (isDarkMode()) {
            BG = Color.rgb(18, 17, 25);
            SURFACE = Color.rgb(29, 26, 39);
            SURFACE_ALT = Color.rgb(39, 35, 52);
            INPUT_BG = Color.rgb(34, 30, 45);
            TEXT = Color.rgb(244, 241, 255);
            MUTED = Color.rgb(181, 175, 201);
            PRIMARY = Color.rgb(155, 140, 255);
            PRIMARY_DARK = Color.rgb(184, 172, 255);
            SUCCESS = Color.rgb(94, 212, 168);
            WARNING = Color.rgb(255, 199, 102);
            DANGER = Color.rgb(255, 143, 163);
            BORDER = Color.argb(45, 255, 255, 255);
            ON_PRIMARY = Color.rgb(20, 16, 32);
        } else {
            BG = Color.rgb(247, 245, 252);
            SURFACE = Color.WHITE;
            SURFACE_ALT = Color.rgb(242, 240, 250);
            INPUT_BG = Color.rgb(252, 251, 255);
            TEXT = Color.rgb(23, 21, 42);
            MUTED = Color.rgb(104, 100, 126);
            PRIMARY = Color.rgb(91, 75, 219);
            PRIMARY_DARK = Color.rgb(68, 54, 184);
            SUCCESS = Color.rgb(17, 122, 85);
            WARNING = Color.rgb(162, 100, 0);
            DANGER = Color.rgb(179, 52, 79);
            BORDER = Color.argb(24, 36, 30, 80);
            ON_PRIMARY = Color.WHITE;
        }
    }

    private int withAlpha(int color, int alpha) {
        return Color.argb(alpha, Color.red(color), Color.green(color), Color.blue(color));
    }

    private View tlsCard() {
        LinearLayout card = card();
        card.addView(text("Sicurezza TLS", 17, TEXT, Typeface.BOLD));
        card.addView(text("Opzionale. Per HTTPS puoi fissare l'impronta SHA-256 del certificato del server. Incolla solo i caratteri esadecimali.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        certPinInput = editText("SHA-256 del certificato", InputType.TYPE_CLASS_TEXT);
        certPinInput.setText(prefs.getString("server_cert_pin", ""));
        card.addView(certPinInput, matchTop(dp(10)));
        Button save = secondaryButton("Salva certificate pin");
        save.setOnClickListener(view -> {
            String pin = certPinInput.getText().toString().replaceAll("[^0-9A-Fa-f]", "").toLowerCase(Locale.ROOT);
            prefs.edit().putString("server_cert_pin", pin).apply();
            api.setCertificatePin(pin);
            toast(pin.isEmpty() ? "Certificate pin rimosso." : "Certificate pin salvato.");
        });
        card.addView(save, matchTop(dp(8)));
        return card;
    }

    private View themeCard() {
        LinearLayout card = card();
        card.addView(text("Aspetto", 17, TEXT, Typeface.BOLD));
        String mode = prefs.getString("theme_mode", "system");
        String label = "system".equals(mode) ? "Segue il sistema" : ("dark".equals(mode) ? "Tema scuro" : "Tema chiaro");
        TextView current = text("Tema attuale: " + label, 12, MUTED, Typeface.NORMAL);
        card.addView(current, matchTop(dp(4)));
        Button change = secondaryButton("Cambia tema");
        change.setOnClickListener(view -> {
            String[] themes = {"Segui il sistema", "Chiaro", "Scuro"};
            String[] values = {"system", "light", "dark"};
            int selected = "dark".equals(mode) ? 2 : ("light".equals(mode) ? 1 : 0);
            new AlertDialog.Builder(this)
                .setTitle("Tema dell'app")
                .setSingleChoiceItems(themes, selected, (dialog, which) -> {
                    prefs.edit().putString("theme_mode", values[which]).apply();
                    dialog.dismiss();
                    recreate();
                })
                .setNegativeButton("Annulla", null)
                .show();
        });
        card.addView(change, matchTop(dp(10)));
        return card;
    }

    private View infoCard() {
        LinearLayout card = card();
        card.addView(text("Informazioni", 17, TEXT, Typeface.BOLD));
        card.addView(text("Teo 1.0 · pronto per Android 17\nLe foto vengono compresse sul telefono. Il server viene contattato solo su reti fidate, VPN o emulatore locale.", 12, MUTED, Typeface.NORMAL), matchTop(dp(6)));
        return card;
    }

    private View serverCard() {
        LinearLayout card = card();
        card.addView(text("Server Teo", 17, TEXT, Typeface.BOLD));
        card.addView(text("Usa 10.0.2.2:8765 dall'emulatore, oppure l'IP LAN del server dal telefono.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));

        serverUrlInput = editText(DEFAULT_SERVER_URL, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        serverUrlInput.setText(api.getBaseUrl());
        card.addView(serverUrlInput, matchTop(dp(12)));

        Button connect = primaryButton("Salva e connetti");
        connect.setOnClickListener(view -> saveServerAndConnect());
        card.addView(connect, matchTop(dp(10)));
        Button test = secondaryButton("Verifica connessione server");
        test.setOnClickListener(view -> testServerConnection());
        card.addView(test, matchTop(dp(8)));
        serverTestStatus = text("", 12, MUTED, Typeface.NORMAL);
        card.addView(serverTestStatus, matchTop(dp(6)));
        return card;
    }

    private LinearLayout loginCard() {
        LinearLayout card = card();
        card.addView(text("Accesso richiesto", 17, TEXT, Typeface.BOLD));
        card.addView(text("Inserisci la password configurata nel backend.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        passwordInput = editText("Password", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        card.addView(passwordInput, matchTop(dp(12)));
        Button login = primaryButton("Accedi");
        login.setOnClickListener(view -> login());
        card.addView(login, matchTop(dp(10)));
        return card;
    }

    private View uploadCard() {
        LinearLayout card = card();
        card.addView(text("Nuova lezione", 20, TEXT, Typeface.BOLD));
        card.addView(text("Seleziona foto o PDF. Le foto vengono ottimizzate localmente; i PDF vengono divisi automaticamente in parti per ridurre token e tempi.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));

        LinearLayout sourceButtons = new LinearLayout(this);
        sourceButtons.setOrientation(LinearLayout.HORIZONTAL);
        sourceButtons.setPadding(0, dp(12), 0, 0);
        Button gallery = secondaryButton("Foto");
        gallery.setOnClickListener(view -> pickImages());
        sourceButtons.addView(gallery, weighted());
        Button pdf = secondaryButton("PDF");
        pdf.setOnClickListener(view -> pickPdf());
        sourceButtons.addView(pdf, weightedWithStart(dp(8)));
        Button camera = secondaryButton("Scatta foto");
        camera.setOnClickListener(view -> takePhoto());
        sourceButtons.addView(camera, weightedWithStart(dp(8)));
        card.addView(sourceButtons);

        selectedContainer = new LinearLayout(this);
        selectedContainer.setOrientation(LinearLayout.HORIZONTAL);
        selectedContainer.setGravity(Gravity.CENTER_VERTICAL);
        HorizontalScrollView previewScroll = new HorizontalScrollView(this);
        previewScroll.setHorizontalScrollBarEnabled(false);
        previewScroll.addView(selectedContainer);
        card.addView(previewScroll, matchTop(dp(10)));
        LinearLayout reviewRow = new LinearLayout(this);
        reviewRow.setOrientation(LinearLayout.HORIZONTAL);
        reviewRow.setGravity(Gravity.CENTER_VERTICAL);
        reviewRow.setPadding(0, dp(6), 0, 0);
        TextView reviewHint = text("Tocca una miniatura per riordinare o rimuovere.", 11, MUTED, Typeface.NORMAL);
        reviewRow.addView(reviewHint, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button reviewImages = smallButton("Rivedi");
        reviewImages.setOnClickListener(view -> showReviewImagesDialog());
        reviewRow.addView(reviewImages);
        card.addView(reviewRow);
        renderSelectedFiles();

        LinearLayout courseField = new LinearLayout(this);
        courseField.setOrientation(LinearLayout.VERTICAL);
        courseField.addView(text("Corso", 12, MUTED, Typeface.BOLD));
        LinearLayout courseRow = new LinearLayout(this);
        courseRow.setOrientation(LinearLayout.HORIZONTAL);
        courseRow.setGravity(Gravity.CENTER_VERTICAL);
        courseSpinner = new Spinner(this);
        courseAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, courses);
        courseAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        courseSpinner.setAdapter(courseAdapter);
        courseSpinner.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override
            public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                TeoModels.CourseItem selected = getSelectedCourseItem();
                String selectedId = selected == null ? "" : selected.id;
                String selectedName = selected == null || selected.isPlaceholder() ? "" : selected.name;
                prefs.edit()
                    .putString(KEY_SELECTED_COURSE_ID, selectedId)
                    .putString(KEY_SELECTED_COURSE_NAME, selectedName)
                    .apply();
                onCourseChanged(selected);
            }

            @Override
            public void onNothingSelected(AdapterView<?> parent) {
            }
        });
        courseRow.addView(courseSpinner, weighted());
        Button addCourse = secondaryButton("+ Corso");
        addCourse.setMinHeight(dp(42));
        addCourse.setOnClickListener(view -> showCreateCourseDialog());
        LinearLayout.LayoutParams addCourseParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        addCourseParams.setMarginStart(dp(8));
        courseRow.addView(addCourse, addCourseParams);
        Button manageCourses = smallButton("Gestisci");
        LinearLayout.LayoutParams manageCourseParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        manageCourseParams.setMarginStart(dp(6));
        manageCourses.setOnClickListener(view -> showManageCoursesDialog());
        courseRow.addView(manageCourses, manageCourseParams);
        courseField.addView(courseRow, matchTop(dp(6)));
        card.addView(courseField, matchTop(dp(12)));

        LinearLayout lessonField = new LinearLayout(this);
        lessonField.setOrientation(LinearLayout.VERTICAL);
        lessonField.addView(text("Lezione specifica", 12, MUTED, Typeface.BOLD));
        lessonSpinner = new Spinner(this);
        lessons.add(TeoModels.LessonItem.automaticNew());
        lessonAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, lessons);
        lessonAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        lessonSpinner.setAdapter(lessonAdapter);
        lessonField.addView(lessonSpinner, matchTop(dp(6)));
        card.addView(lessonField, matchTop(dp(10)));

        dateInput = editText("AAAA-MM-GG (facoltativa)", InputType.TYPE_CLASS_DATETIME);
        dateInput.setFocusable(false);
        dateInput.setClickable(true);
        dateInput.setOnClickListener(view -> chooseDate());
        card.addView(field("Data lezione (opzionale)", dateInput), matchTop(dp(10)));

        titleInput = editText("Es. Integrali doppi", InputType.TYPE_CLASS_TEXT);
        card.addView(field("Titolo (opzionale)", titleInput), matchTop(dp(10)));

        tagsInput = editText("es. integrali, esercizi", InputType.TYPE_CLASS_TEXT);
        card.addView(field("Tag", tagsInput), matchTop(dp(10)));

        notesInput = editText("Istruzioni per l'AI: mantieni le formule, evidenzia le definizioni…", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        notesInput.setMinLines(2);
        notesInput.setGravity(Gravity.TOP);
        card.addView(field("Istruzioni per l'AI", notesInput), matchTop(dp(10)));

        LinearLayout actionRow = new LinearLayout(this);
        actionRow.setOrientation(LinearLayout.HORIZONTAL);
        actionRow.setGravity(Gravity.CENTER_VERTICAL);
        uploadButton = primaryButton("Metti in coda");
        uploadButton.setOnClickListener(view -> uploadNotes());
        actionRow.addView(uploadButton, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        uploadProgress = new ProgressBar(this);
        uploadProgress.setVisibility(View.GONE);
        actionRow.addView(uploadProgress, new LinearLayout.LayoutParams(dp(34), dp(34)));
        card.addView(actionRow, matchTop(dp(16)));

        uploadStatus = text("Foto e PDF vengono salvati nella coda locale. I PDF vengono divisi automaticamente in parti prima dell'analisi AI.", 12, MUTED, Typeface.NORMAL);
        card.addView(uploadStatus, matchTop(dp(6)));
        return card;
    }

    private boolean isPdf(UploadPart part) {
        return part != null && ("application/pdf".equalsIgnoreCase(part.mimeType)
            || (part.fileName != null && part.fileName.toLowerCase(Locale.ITALY).endsWith(".pdf")));
    }

    private void renderSelectedFiles() {
        if (selectedContainer == null) return;
        selectedContainer.removeAllViews();
        if (selectedFiles.isEmpty()) {
            TextView empty = text("Nessun file selezionato.", 12, MUTED, Typeface.NORMAL);
            empty.setPadding(dp(2), dp(8), dp(2), dp(8));
            selectedContainer.addView(empty);
            return;
        }

        for (int index = 0; index < selectedFiles.size(); index++) {
            UploadPart part = selectedFiles.get(index);
            FrameLayout frame = new FrameLayout(this);
            LinearLayout.LayoutParams frameParams = new LinearLayout.LayoutParams(dp(88), dp(88));
            if (index > 0) frameParams.setMarginStart(dp(8));
            frame.setLayoutParams(frameParams);

            if (isPdf(part)) {
                TextView pdf = text("PDF", 13, DANGER, Typeface.BOLD);
                pdf.setGravity(Gravity.CENTER);
                pdf.setBackgroundColor(SURFACE_ALT);
                pdf.setContentDescription("PDF " + (index + 1));
                pdf.setOnClickListener(view -> showReviewImagesDialog());
                frame.addView(pdf, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
            } else {
                ImageView image = new ImageView(this);
                image.setScaleType(ImageView.ScaleType.CENTER_CROP);
                image.setBackgroundColor(SURFACE_ALT);
                image.setContentDescription("Anteprima " + (index + 1));
                image.setOnClickListener(view -> showReviewImagesDialog());
                ThumbnailLoader.load(this, part.uri, dp(88), image);
                frame.addView(image, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
            }

            TextView remove = text("×", 18, ON_PRIMARY, Typeface.BOLD);
            remove.setGravity(Gravity.CENTER);
            GradientDrawable removeBg = new GradientDrawable();
            removeBg.setColor(Color.argb(190, 20, 16, 45));
            removeBg.setCornerRadius(dp(12));
            remove.setBackground(removeBg);
            FrameLayout.LayoutParams removeParams = new FrameLayout.LayoutParams(dp(24), dp(24), Gravity.TOP | Gravity.END);
            removeParams.setMargins(0, dp(4), dp(4), 0);
            final int removeIndex = index;
            remove.setContentDescription("Rimuovi file " + (index + 1));
            remove.setOnClickListener(view -> {
                selectedFiles.remove(removeIndex);
                renderSelectedFiles();
            });
            frame.addView(remove, removeParams);
            selectedContainer.addView(frame);
        }
    }

    private void loadCourses() {
        courses.clear();
        courses.add(TeoModels.CourseItem.placeholder());
        List<TeoModels.CourseItem> stored = TeoJsonParser.deserializeCourses(prefs.getString(KEY_COURSES_JSON, "[]"));
        for (TeoModels.CourseItem item : stored) {
            if (!item.name.isEmpty() && findCourseIndex(item.id, item.name) < 0) {
                courses.add(item);
            }
        }
        if (courseAdapter != null) courseAdapter.notifyDataSetChanged();
        String selectedId = prefs.getString(KEY_SELECTED_COURSE_ID, "");
        String selectedName = prefs.getString(KEY_SELECTED_COURSE_NAME, "");
        int index = findCourseIndex(selectedId, selectedName);
        if (index > 0 && courseSpinner != null) {
            courseSpinner.setSelection(index);
            onCourseChanged(courses.get(index));
        } else {
            resetLessonsList(Collections.emptyList());
        }
    }

    private void saveCourses() {
        prefs.edit().putString(KEY_COURSES_JSON, TeoJsonParser.serializeCourses(courses)).apply();
    }

    private int findCourseIndex(String id, String name) {
        if (id != null && !id.isEmpty()) {
            for (int i = 0; i < courses.size(); i += 1) {
                if (id.equals(courses.get(i).id)) return i;
            }
        }
        if (name != null && !name.isEmpty()) {
            for (int i = 0; i < courses.size(); i += 1) {
                TeoModels.CourseItem item = courses.get(i);
                if (!item.isPlaceholder() && name.equalsIgnoreCase(item.name)) return i;
            }
        }
        return -1;
    }

    private TeoModels.CourseItem getSelectedCourseItem() {
        if (courseSpinner == null) return null;
        Object selected = courseSpinner.getSelectedItem();
        if (!(selected instanceof TeoModels.CourseItem)) return null;
        TeoModels.CourseItem item = (TeoModels.CourseItem) selected;
        return item.isPlaceholder() ? null : item;
    }

    private TeoModels.LessonItem getSelectedLessonItem() {
        if (lessonSpinner == null) return null;
        Object selected = lessonSpinner.getSelectedItem();
        if (!(selected instanceof TeoModels.LessonItem)) return null;
        TeoModels.LessonItem item = (TeoModels.LessonItem) selected;
        return item.isAutomaticNew() ? null : item;
    }

    private void onCourseChanged(TeoModels.CourseItem selected) {
        String nextCourseId = selected == null ? "" : selected.id;
        boolean sameCourse = !nextCourseId.isEmpty() && nextCourseId.equals(activeLessonCourseId);
        activeLessonCourseId = nextCourseId;
        if (!sameCourse) {
            if (nextCourseId.isEmpty()) {
                resetLessonsList(Collections.emptyList());
                return;
            }
            List<TeoModels.LessonItem> cached = TeoJsonParser.deserializeLessons(
                prefs.getString(KEY_LESSONS_CACHE_PREFIX + nextCourseId, "[]")
            );
            resetLessonsList(cached);
        }
        if (!nextCourseId.isEmpty() && authenticated && serverNetworkAllowed(false)) {
            fetchCourseLessons(nextCourseId);
        }
    }

    private void resetLessonsList(List<TeoModels.LessonItem> items) {
        lessons.clear();
        lessons.add(TeoModels.LessonItem.automaticNew());
        if (items != null) {
            for (TeoModels.LessonItem item : items) {
                if (item != null && !item.isAutomaticNew()) lessons.add(item);
            }
        }
        if (lessonAdapter != null) lessonAdapter.notifyDataSetChanged();
        if (lessonSpinner != null) lessonSpinner.setSelection(0);
    }

    private void fetchCourseLessons(String courseId) {
        if (courseId == null || courseId.isEmpty() || !serverNetworkAllowed(false)) return;
        executor.execute(() -> {
            try {
                ApiResponse response = api.get("/api/courses/" + courseId + "/lessons");
                if (!response.isOk()) return;
                List<TeoModels.LessonItem> fetched = TeoJsonParser.parseLessonsResponse(response.body);
                prefs.edit().putString(KEY_LESSONS_CACHE_PREFIX + courseId, TeoJsonParser.serializeLessons(fetched)).apply();
                runOnUiThread(() -> {
                    TeoModels.CourseItem current = getSelectedCourseItem();
                    if (current != null && courseId.equals(current.id)) {
                        String previouslySelectedLessonId = "";
                        TeoModels.LessonItem currentLesson = getSelectedLessonItem();
                        if (currentLesson != null) previouslySelectedLessonId = currentLesson.id;
                        resetLessonsList(fetched);
                        if (!previouslySelectedLessonId.isEmpty() && lessonSpinner != null) {
                            for (int i = 0; i < lessons.size(); i += 1) {
                                if (previouslySelectedLessonId.equals(lessons.get(i).id)) {
                                    lessonSpinner.setSelection(i);
                                    break;
                                }
                            }
                        }
                    }
                });
            } catch (Exception ignored) {
            }
        });
    }

    private void addCourse(String name) {
        String clean = name == null ? "" : name.trim();
        if (clean.isEmpty()) {
            toast("Inserisci il nome del corso.");
            return;
        }
        int existing = findCourseIndex("", clean);
        if (existing > 0) {
            courseSpinner.setSelection(existing);
            toast("Corso selezionato: " + courses.get(existing).name);
            return;
        }

        if (serverNetworkAllowed(false) && authenticated) {
            executor.execute(() -> {
                try {
                    ApiResponse response = api.postJson("/api/courses", TeoJsonParser.buildCreateCoursePayload(clean));
                    if (response.isOk()) {
                        TeoModels.CourseItem created = TeoJsonParser.parseCourse(response.body);
                        if (created != null && !created.name.isEmpty()) {
                            runOnUiThread(() -> selectOrAddCourse(created, "Corso creato su Teo: " + created.name));
                            return;
                        }
                    }
                } catch (Exception ignored) {
                }
                runOnUiThread(() -> selectOrAddCourse(
                    new TeoModels.CourseItem("", clean, "", 0),
                    "Server non raggiungibile: corso salvato localmente (" + clean + ")"
                ));
            });
        } else {
            selectOrAddCourse(new TeoModels.CourseItem("", clean, "", 0), "Corso salvato localmente: " + clean);
        }
    }

    private void selectOrAddCourse(TeoModels.CourseItem course, String message) {
        unhideCourse(course.name);
        int idx = findCourseIndex(course.id, course.name);
        if (idx > 0) {
            courses.set(idx, course);
        } else {
            courses.add(course);
            idx = courses.size() - 1;
        }
        courseAdapter.notifyDataSetChanged();
        saveCourses();
        courseSpinner.setSelection(idx);
        prefs.edit()
            .putString(KEY_SELECTED_COURSE_ID, course.id)
            .putString(KEY_SELECTED_COURSE_NAME, course.name)
            .apply();
        onCourseChanged(course);
        toast(message);
    }

    private void showCreateCourseDialog() {
        EditText input = editText("Es. Meccanica del volo", InputType.TYPE_CLASS_TEXT);
        input.setPadding(dp(14), dp(10), dp(14), dp(10));
        new AlertDialog.Builder(this)
            .setTitle("Nuovo corso")
            .setMessage("Se sei connesso a Teo il corso verrà creato sul server; altrimenti resterà salvato localmente sul telefono.")
            .setView(input)
            .setNegativeButton("Annulla", null)
            .setPositiveButton("Crea corso", (dialog, which) -> addCourse(input.getText().toString()))
            .show();
    }

    private void fetchServerCourses() {
        if (!serverNetworkAllowed(false)) return;
        executor.execute(() -> {
            try {
                ApiResponse response = api.get("/api/courses");
                if (!response.isOk()) return;
                List<TeoModels.CourseItem> serverCourses = TeoJsonParser.parseCoursesResponse(response.body);
                runOnUiThread(() -> mergeServerCourses(serverCourses));
            } catch (Exception ignored) {
            }
        });
    }

    private void mergeServerCourses(List<TeoModels.CourseItem> serverCourses) {
        boolean changed = false;
        TeoModels.CourseItem selected = getSelectedCourseItem();
        String selectedId = selected == null ? prefs.getString(KEY_SELECTED_COURSE_ID, "") : selected.id;
        String selectedName = selected == null ? prefs.getString(KEY_SELECTED_COURSE_NAME, "") : selected.name;
        List<String> hidden = hiddenCourses();

        for (TeoModels.CourseItem srv : serverCourses) {
            if (srv.name.isEmpty() || hidden.contains(srv.name)) continue;
            int idx = findCourseIndex(srv.id, srv.name);
            if (idx > 0) {
                TeoModels.CourseItem cur = courses.get(idx);
                if (!cur.id.equals(srv.id) || !cur.name.equals(srv.name) || cur.totalLessons != srv.totalLessons) {
                    courses.set(idx, srv);
                    changed = true;
                }
            } else {
                courses.add(srv);
                changed = true;
            }
        }
        if (changed) {
            courseAdapter.notifyDataSetChanged();
            saveCourses();
        }
        int index = findCourseIndex(selectedId, selectedName);
        if (index > 0 && courseSpinner != null) {
            if (courseSpinner.getSelectedItemPosition() != index) {
                courseSpinner.setSelection(index);
            }
            TeoModels.CourseItem current = courses.get(index);
            if (!current.id.isEmpty()) {
                prefs.edit()
                    .putString(KEY_SELECTED_COURSE_ID, current.id)
                    .putString(KEY_SELECTED_COURSE_NAME, current.name)
                    .apply();
                fetchCourseLessons(current.id);
            }
        }
    }

    private View networkCard() {
        networkPanel = card();
        networkPanel.addView(text("Rete Wi-Fi", 20, TEXT, Typeface.BOLD));
        networkPanel.addView(text("Per proteggere foto e sessione, l'app contatta il server solo da reti Wi-Fi che hai autorizzato.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        networkStatusView = text("Verifica rete…", 13, MUTED, Typeface.NORMAL);
        networkPanel.addView(networkStatusView, matchTop(dp(10)));
        networkCompatibilityCheck = new CheckBox(this);
        networkCompatibilityCheck.setText("Modalità compatibilità rete locale");
        networkCompatibilityCheck.setTextColor(MUTED);
        networkCompatibilityCheck.setContentDescription("Consenti connessione al server su Wi-Fi locale senza identificazione SSID");
        networkCompatibilityCheck.setChecked(TrustedNetworkManager.isCompatibilityMode(this));
        networkCompatibilityCheck.setOnCheckedChangeListener((button, checked) -> {
            TrustedNetworkManager.setCompatibilityMode(this, checked);
            refreshNetworkStatus();
            if (checked) {
                toast("Compatibilità attiva: il server verrà contattato su qualsiasi Wi-Fi locale. Usa HTTPS o VPN per la massima sicurezza.");
                if (serverNetworkAllowed(false)) {
                    UploadScheduler.schedule(this);
                    checkServerAndAuth();
                }
            }
        });
        networkPanel.addView(networkCompatibilityCheck, matchTop(dp(4)));

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        actions.setPadding(0, dp(8), 0, 0);
        networkActionButton = secondaryButton("Rendi questa rete fidata");
        networkActionButton.setOnClickListener(view -> onNetworkAction());
        actions.addView(networkActionButton, weighted());
        networkManageButton = smallButton("Gestisci");
        networkManageButton.setOnClickListener(view -> showTrustedNetworks());
        LinearLayout.LayoutParams manageParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        manageParams.setMarginStart(dp(8));
        actions.addView(networkManageButton, manageParams);
        networkPanel.addView(actions);
        return networkPanel;
    }

    private void refreshNetworkStatus() {
        if (networkStatusView == null) return;
        boolean fineLocation = TrustedNetworkManager.hasFineLocationPermission(this);
        boolean nearbyWifi = TrustedNetworkManager.hasNearbyWifiPermission(this);
        boolean localNetwork = TrustedNetworkManager.hasLocalNetworkPermission(this);
        boolean locationEnabled = TrustedNetworkManager.isLocationEnabled(this);
        String label = TrustedNetworkManager.currentNetworkLabel(this);
        if (topStatusView != null) {
            boolean trusted = TrustedNetworkManager.isOnVpn(this) || TrustedNetworkManager.isCurrentNetworkTrusted(this);
            if (TrustedNetworkManager.isCompatibilityMode(this)) {
                topStatusView.setText("Compatibilità rete attiva");
                topStatusView.setTextColor(WARNING);
            } else {
                topStatusView.setText(trusted ? "Rete sicura" : "Rete non autorizzata");
                topStatusView.setTextColor(trusted ? SUCCESS : WARNING);
            }
        }
        networkStatusView.setText("Rete attuale: " + label
            + "\nPermesso posizione precisa: " + (fineLocation ? "sì" : "no")
            + " · Permesso Wi-Fi: " + (nearbyWifi ? "sì" : "no")
            + " · Permesso rete locale: " + (localNetwork ? "sì" : "no")
            + " · Posizione di sistema: " + (locationEnabled ? "attiva" : "disattiva"));
        if (!localNetwork) {
            networkActionButton.setText("Consenti accesso rete locale");
            networkActionButton.setEnabled(true);
        } else if (!fineLocation || !nearbyWifi) {
            networkActionButton.setText("Consenti accesso rete");
            networkActionButton.setEnabled(true);
        } else if (!locationEnabled && TrustedNetworkManager.isOnWifi(this)) {
            networkActionButton.setText("Apri impostazioni posizione");
            networkActionButton.setEnabled(true);
        } else if (TrustedNetworkManager.isOnVpn(this)) {
            networkActionButton.setText("VPN attiva");
            networkActionButton.setEnabled(false);
        } else if (!TrustedNetworkManager.isOnWifi(this)) {
            networkActionButton.setText("Nessun Wi-Fi connesso");
            networkActionButton.setEnabled(false);
        } else {
            String ssid = TrustedNetworkManager.currentSsid(this);
            if (ssid.isEmpty()) {
                String fingerprint = TrustedNetworkManager.currentNetworkFingerprint(this);
                if (fingerprint.isEmpty()) {
                    networkActionButton.setText("Apri impostazioni posizione");
                } else if (TrustedNetworkManager.trustedFingerprints(this).contains(fingerprint)) {
                    networkActionButton.setText("Rimuovi fiducia dall'impronta rete");
                } else {
                    networkActionButton.setText("Autorizza impronta rete corrente");
                }
                networkActionButton.setEnabled(true);
            } else if (TrustedNetworkManager.trustedSsids(this).contains(ssid)) {
                networkActionButton.setText("Rimuovi fiducia da questa rete");
                networkActionButton.setEnabled(true);
            } else {
                networkActionButton.setText("Rendi questa rete fidata");
                networkActionButton.setEnabled(true);
            }
        }
        boolean hasTrusted = !TrustedNetworkManager.trustedSsids(this).isEmpty() || !TrustedNetworkManager.trustedFingerprints(this).isEmpty();
        networkManageButton.setVisibility(hasTrusted ? View.VISIBLE : View.GONE);
    }

    private void onNetworkAction() {
        if (!TrustedNetworkManager.hasFineLocationPermission(this)
            || !TrustedNetworkManager.hasNearbyWifiPermission(this)
            || !TrustedNetworkManager.hasLocalNetworkPermission(this)) {
            requestNetworkPermissions();
            return;
        }
        if (!TrustedNetworkManager.isLocationEnabled(this)) {
            openLocationSettings();
            return;
        }
        String ssid = TrustedNetworkManager.currentSsid(this);
        String fingerprint = TrustedNetworkManager.currentNetworkFingerprint(this);
        if (ssid.isEmpty() && fingerprint.isEmpty()) {
            toast("Android non espone l'SSID e non è possibile calcolare l'impronta della rete.");
            openLocationSettings();
            return;
        }
        boolean trusted = (!ssid.isEmpty() && TrustedNetworkManager.trustedSsids(this).contains(ssid))
            || (!fingerprint.isEmpty() && TrustedNetworkManager.trustedFingerprints(this).contains(fingerprint));
        if (trusted) {
            TrustedNetworkManager.forgetCurrentNetwork(this);
            toast("Rete rimossa dalle reti fidate.");
            refreshNetworkStatus();
            return;
        }
        TrustedNetworkManager.trustCurrentNetwork(this);
        toast(ssid.isEmpty()
            ? "Impronta rete autorizzata: " + TrustedNetworkManager.shortFingerprint(fingerprint)
            : "Rete fidata salvata: " + ssid);
        refreshNetworkStatus();
        if (serverNetworkAllowed(false)) {
            UploadScheduler.schedule(this);
            checkServerAndAuth();
        }
    }

    private void showTrustedNetworks() {
        List<String> ssids = TrustedNetworkManager.trustedSsids(this);
        List<String> fingerprints = TrustedNetworkManager.trustedFingerprints(this);
        List<String> labels = new ArrayList<>();
        List<String> types = new ArrayList<>();
        List<String> values = new ArrayList<>();
        for (String ssid : ssids) {
            labels.add("Wi-Fi: " + ssid);
            types.add("ssid");
            values.add(ssid);
        }
        for (String fingerprint : fingerprints) {
            labels.add("Impronta rete: " + TrustedNetworkManager.shortFingerprint(fingerprint));
            types.add("fingerprint");
            values.add(fingerprint);
        }
        if (labels.isEmpty()) {
            toast("Nessuna rete fidata configurata.");
            return;
        }
        String[] items = labels.toArray(new String[0]);
        new AlertDialog.Builder(this)
            .setTitle("Reti fidate")
            .setItems(items, (dialog, which) -> new AlertDialog.Builder(this)
                .setTitle("Rimuovere questa fiducia?")
                .setMessage(items[which])
                .setNegativeButton("Annulla", null)
                .setPositiveButton("Rimuovi", (confirm, ignored) -> {
                    if ("ssid".equals(types.get(which))) {
                        TrustedNetworkManager.removeTrustedSsid(this, values.get(which));
                    } else {
                        TrustedNetworkManager.removeTrustedFingerprint(this, values.get(which));
                    }
                    refreshNetworkStatus();
                    toast("Rete rimossa.");
                })
                .show())
            .setNegativeButton("Chiudi", null)
            .show();
    }

    private void requestNetworkPermissions() {
        TrustedNetworkManager.markLocationPrompted(this);
        List<String> missing = new ArrayList<>();
        if (!TrustedNetworkManager.hasFineLocationPermission(this)) missing.add(Manifest.permission.ACCESS_FINE_LOCATION);
        if (!TrustedNetworkManager.hasNearbyWifiPermission(this) && Build.VERSION.SDK_INT >= 33) missing.add("android.permission.NEARBY_WIFI_DEVICES");
        if (!TrustedNetworkManager.hasLocalNetworkPermission(this)) missing.add("android.permission.ACCESS_LOCAL_NETWORK");
        if (missing.isEmpty()) {
            refreshNetworkStatus();
            return;
        }
        requestPermissions(missing.toArray(new String[0]), REQUEST_NETWORK_PERMISSIONS);
    }

    private void openLocationSettings() {
        try {
            startActivity(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS));
        } catch (Exception error) {
            toast("Apri manualmente le impostazioni Android → Posizione.");
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQUEST_NETWORK_PERMISSIONS) {
            refreshNetworkStatus();
            if (TrustedNetworkManager.hasWifiPermission(this) && TrustedNetworkManager.hasLocalNetworkPermission(this)) {
                if (!TrustedNetworkManager.isLocationEnabled(this)) {
                    toast("Permesso concesso. Attiva ora la posizione di sistema per leggere l'SSID.");
                    openLocationSettings();
                } else {
                    toast("Permesso rete concesso. Ora puoi verificare la connessione al server.");
                    if (serverNetworkAllowed(false)) checkServerAndAuth();
                }
            } else {
                toast("Servono posizione precisa, Dispositivi Wi-Fi vicini e permesso Rete locale.");
            }
        }
    }

    private boolean serverNetworkAllowed(boolean showMessage) {
        if (TrustedNetworkManager.canContactServer(this, api.getBaseUrl())) return true;
        if (showMessage) {
            String reason = TrustedNetworkManager.connectionBlockReason(this, api.getBaseUrl());
            uploadStatus.setText("Connessione bloccata: " + reason);
            toast(reason);
            refreshNetworkStatus();
            selectTab(TAB_SETTINGS);
        }
        return false;
    }

    private View queueCard() {
        queuePanel = card();
        queuePanel.addView(text("Coda di caricamento", 20, TEXT, Typeface.BOLD));
        queuePanel.addView(text("Le foto restano sul telefono e vengono inviate automaticamente quando la rete e il server sono disponibili.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        queueStatusView = text("Nessun caricamento in sospeso.", 13, MUTED, Typeface.NORMAL);
        row.addView(queueStatusView, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        queueProgress = new ProgressBar(this);
        queueProgress.setVisibility(View.GONE);
        row.addView(queueProgress, new LinearLayout.LayoutParams(dp(32), dp(32)));
        queuePanel.addView(row, matchTop(dp(10)));
        queueItemsContainer = new LinearLayout(this);
        queueItemsContainer.setOrientation(LinearLayout.VERTICAL);
        queuePanel.addView(queueItemsContainer);

        queueRetryButton = secondaryButton("Riprova caricamenti falliti");
        queueRetryButton.setVisibility(View.GONE);
        queueRetryButton.setOnClickListener(view -> {
            UploadQueueStore.retryFailed(this);
            refreshQueueStatus();
            UploadScheduler.schedule(this);
            toast("Coda riattivata.");
        });
        queuePanel.addView(queueRetryButton, matchTop(dp(8)));
        return queuePanel;
    }

    private void refreshQueueStatus() {
        if (queueStatusView == null) return;
        int pending = UploadQueueStore.pendingCount(this);
        int failed = UploadQueueStore.failedCount(this);
        if (queueTabLabel != null) queueTabLabel.setText(pending + failed > 0 ? "Coda (" + (pending + failed) + ")" : "Coda");
        if (pending == 0 && failed == 0) {
            queueStatusView.setText("Nessun caricamento in sospeso.");
            queueProgress.setVisibility(View.GONE);
            queueRetryButton.setVisibility(View.GONE);
            if (queueItemsContainer != null) queueItemsContainer.removeAllViews();
            return;
        }
        StringBuilder textValue = new StringBuilder();
        if (pending > 0) textValue.append(pending).append(pending == 1 ? " caricamento in attesa" : " caricamenti in attesa");
        if (failed > 0) {
            if (textValue.length() > 0) textValue.append(" · ");
            textValue.append(failed).append(failed == 1 ? " fallito" : " falliti");
            String lastError = UploadQueueStore.lastError(this);
            if (!lastError.isEmpty()) textValue.append("\n").append(lastError);
        }
        queueStatusView.setText(textValue.toString());
        queueProgress.setVisibility(pending > 0 ? View.VISIBLE : View.GONE);
        queueRetryButton.setVisibility(failed > 0 ? View.VISIBLE : View.GONE);
        renderQueueItems();
    }

    @android.annotation.SuppressLint("UnspecifiedRegisterReceiverFlag")
    private void registerQueueUpdates() {
        if (queueReceiver != null) return;
        queueReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                refreshQueueStatus();
                loadJobs(true);
            }
        };
        IntentFilter filter = new IntentFilter(UploadQueueStore.ACTION_QUEUE_UPDATED);
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(queueReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
        else registerReceiver(queueReceiver, filter);
    }

    private void unregisterQueueUpdates() {
        if (queueReceiver == null) return;
        try { unregisterReceiver(queueReceiver); } catch (Exception ignored) {}
        queueReceiver = null;
    }

    private void registerNetworkUpdates() {
        if (networkCallback != null) return;
        connectivityManager = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        if (connectivityManager == null) return;
        networkCallback = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network network) {
                runOnUiThread(() -> {
                    refreshQueueStatus();
                    refreshNetworkStatus();
                    if (TrustedNetworkManager.canContactServer(MainActivity.this, api.getBaseUrl()) && UploadQueueStore.pendingCount(MainActivity.this) > 0) {
                        UploadScheduler.schedule(MainActivity.this);
                    }
                });
            }
        };
        try { connectivityManager.registerDefaultNetworkCallback(networkCallback); } catch (Exception ignored) {}
    }

    private void unregisterNetworkUpdates() {
        if (connectivityManager == null || networkCallback == null) return;
        try { connectivityManager.unregisterNetworkCallback(networkCallback); } catch (Exception ignored) {}
        networkCallback = null;
    }

    private void showReviewImagesDialog() {
        if (selectedFiles.isEmpty()) {
            toast("Nessun file selezionato.");
            return;
        }
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(16), dp(8), dp(16), dp(8));
        content.addView(text("L'ordine dei file sarà l'ordine delle pagine inviate all'AI. Per i PDF il server mantiene l'ordine delle pagine.", 12, MUTED, Typeface.NORMAL));

        AlertDialog dialog = new AlertDialog.Builder(this)
            .setTitle("Rivedi file")
            .setView(new ScrollView(this) {{ addView(content); }})
            .setNegativeButton("Chiudi", null)
            .create();

        for (int index = 0; index < selectedFiles.size(); index += 1) {
            UploadPart part = selectedFiles.get(index);
            final int position = index;
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(0, dp(8), 0, dp(8));

            if (isPdf(part)) {
                TextView pdf = text("PDF", 12, DANGER, Typeface.BOLD);
                pdf.setGravity(Gravity.CENTER);
                pdf.setBackgroundColor(SURFACE_ALT);
                row.addView(pdf, new LinearLayout.LayoutParams(dp(72), dp(72)));
            } else {
                ImageView image = new ImageView(this);
                image.setScaleType(ImageView.ScaleType.CENTER_CROP);
                image.setContentDescription("Immagine " + (index + 1));
                ThumbnailLoader.load(this, part.uri, dp(72), image);
                row.addView(image, new LinearLayout.LayoutParams(dp(72), dp(72)));
            }

            TextView name = text((index + 1) + ". " + part.fileName, 12, TEXT, Typeface.NORMAL);
            LinearLayout.LayoutParams nameParams = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            nameParams.setMarginStart(dp(10));
            row.addView(name, nameParams);

            Button up = smallButton("↑");
            up.setContentDescription("Sposta su file " + (index + 1));
            up.setEnabled(index > 0);
            up.setOnClickListener(view -> {
                Collections.swap(selectedFiles, position, position - 1);
                renderSelectedFiles();
                dialog.dismiss();
                showReviewImagesDialog();
            });
            row.addView(up);

            Button down = smallButton("↓");
            down.setContentDescription("Sposta giù file " + (index + 1));
            down.setEnabled(index < selectedFiles.size() - 1);
            down.setOnClickListener(view -> {
                Collections.swap(selectedFiles, position, position + 1);
                renderSelectedFiles();
                dialog.dismiss();
                showReviewImagesDialog();
            });
            row.addView(down);

            Button remove = smallButton("×");
            remove.setContentDescription("Rimuovi file " + (index + 1));
            remove.setOnClickListener(view -> {
                selectedFiles.remove(position);
                renderSelectedFiles();
                dialog.dismiss();
                if (!selectedFiles.isEmpty()) showReviewImagesDialog();
            });
            row.addView(remove);
            content.addView(row);
        }
        dialog.show();
    }

    private List<String> hiddenCourses() {
        List<String> result = new ArrayList<>();
        for (String value : TeoJsonParser.deserializeStringList(prefs.getString(KEY_HIDDEN_COURSES, "[]"))) {
            if (!result.contains(value)) result.add(value);
        }
        return result;
    }

    private void saveHiddenCourses(List<String> values) {
        prefs.edit().putString(KEY_HIDDEN_COURSES, TeoJsonParser.serializeStringList(values)).apply();
    }

    private void hideCourse(String name) {
        if (name == null || name.trim().isEmpty()) return;
        List<String> hidden = hiddenCourses();
        if (!hidden.contains(name.trim())) hidden.add(name.trim());
        saveHiddenCourses(hidden);
    }

    private void unhideCourse(String name) {
        if (name == null || name.trim().isEmpty()) return;
        List<String> hidden = hiddenCourses();
        hidden.remove(name.trim());
        saveHiddenCourses(hidden);
    }

    private void showManageCoursesDialog() {
        List<TeoModels.CourseItem> available = new ArrayList<>();
        for (TeoModels.CourseItem course : courses) {
            if (!course.isPlaceholder()) available.add(course);
        }
        if (available.isEmpty()) {
            toast("Non ci sono ancora corsi. Creane uno con + Corso.");
            return;
        }
        String[] items = new String[available.size()];
        for (int i = 0; i < available.size(); i += 1) {
            TeoModels.CourseItem c = available.get(i);
            items[i] = c.id.isEmpty() ? c.name + " (locale)" : c.name;
        }
        new AlertDialog.Builder(this)
            .setTitle("Gestisci corsi")
            .setItems(items, (dialog, which) -> showCourseOptions(available.get(which)))
            .setNegativeButton("Chiudi", null)
            .show();
    }

    private void showCourseOptions(TeoModels.CourseItem course) {
        List<String> actionsList = new ArrayList<>();
        actionsList.add("Seleziona");
        if (course.id.isEmpty()) actionsList.add("Rinomina");
        actionsList.add("Rimuovi dall'elenco");
        String[] actions = actionsList.toArray(new String[0]);

        new AlertDialog.Builder(this)
            .setTitle(course.name)
            .setItems(actions, (dialog, which) -> {
                String action = actions[which];
                if ("Seleziona".equals(action)) {
                    int index = findCourseIndex(course.id, course.name);
                    if (index > 0) courseSpinner.setSelection(index);
                } else if ("Rinomina".equals(action)) {
                    renameLocalCourse(course);
                } else {
                    deleteCourse(course);
                }
            })
            .setNegativeButton("Annulla", null)
            .show();
    }

    private void renameLocalCourse(TeoModels.CourseItem course) {
        EditText input = editText("Nuovo nome corso", InputType.TYPE_CLASS_TEXT);
        input.setText(course.name);
        input.setPadding(dp(14), dp(10), dp(14), dp(10));
        new AlertDialog.Builder(this)
            .setTitle("Rinomina corso locale")
            .setView(input)
            .setNegativeButton("Annulla", null)
            .setPositiveButton("Rinomina", (dialog, which) -> {
                String newName = input.getText().toString().trim();
                if (newName.isEmpty()) {
                    toast("Inserisci un nome valido.");
                    return;
                }
                if (!newName.equalsIgnoreCase(course.name) && findCourseIndex("", newName) > 0) {
                    toast("Esiste già un corso con questo nome.");
                    return;
                }
                int index = findCourseIndex(course.id, course.name);
                TeoModels.CourseItem renamed = new TeoModels.CourseItem(course.id, newName, course.obsidianFolder, course.totalLessons);
                if (index > 0) courses.set(index, renamed);
                if (course.name.equals(prefs.getString(KEY_SELECTED_COURSE_NAME, ""))) {
                    prefs.edit().putString(KEY_SELECTED_COURSE_NAME, newName).apply();
                }
                hideCourse(course.name);
                unhideCourse(newName);
                saveCourses();
                courseAdapter.notifyDataSetChanged();
                int newIndex = findCourseIndex(renamed.id, renamed.name);
                if (newIndex > 0) courseSpinner.setSelection(newIndex);
                toast("Corso rinominato.");
            })
            .show();
    }

    private void deleteCourse(TeoModels.CourseItem course) {
        new AlertDialog.Builder(this)
            .setTitle("Rimuovere il corso dall'elenco?")
            .setMessage(course.name + "\n\nLe lezioni e le note sul server Teo non verranno eliminate.")
            .setNegativeButton("Annulla", null)
            .setPositiveButton("Rimuovi", (dialog, which) -> {
                int index = findCourseIndex(course.id, course.name);
                if (index > 0) courses.remove(index);
                if (course.name.equals(prefs.getString(KEY_SELECTED_COURSE_NAME, ""))
                    || (!course.id.isEmpty() && course.id.equals(prefs.getString(KEY_SELECTED_COURSE_ID, "")))) {
                    courseSpinner.setSelection(0);
                    prefs.edit()
                        .remove(KEY_SELECTED_COURSE_ID)
                        .remove(KEY_SELECTED_COURSE_NAME)
                        .apply();
                    onCourseChanged(null);
                }
                hideCourse(course.name);
                saveCourses();
                courseAdapter.notifyDataSetChanged();
                toast("Corso rimosso dall'elenco locale.");
            })
            .show();
    }

    private void renderQueueItems() {
        if (queueItemsContainer == null) return;
        queueItemsContainer.removeAllViews();
        List<TeoModels.UploadQueueItem> queue = UploadQueueStore.readItems(this);
        for (TeoModels.UploadQueueItem item : queue) {
            if (item == null) continue;
            String id = item.id;
            String status = item.status == null ? "pending" : item.status;
            String course = item.course == null ? "" : item.course;
            String title = item.title == null ? "" : item.title;
            String lessonTitle = item.lessonTitle == null ? "" : item.lessonTitle;
            int fileCount = item.files == null ? 0 : item.files.size();
            String displayTitle = !title.isEmpty() ? title : (!course.isEmpty() ? course : "Appunti");
            if (!course.isEmpty() && !title.isEmpty()) displayTitle = title + " · " + course;

            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.VERTICAL);
            row.setPadding(dp(10), dp(9), dp(10), dp(9));
            GradientDrawable background = new GradientDrawable();
            background.setColor(SURFACE_ALT);
            background.setCornerRadius(dp(10));
            row.setBackground(background);
            row.addView(text(displayTitle, 13, TEXT, Typeface.BOLD));
            if (!lessonTitle.isEmpty()) {
                row.addView(text("Lezione: " + lessonTitle, 11, PRIMARY_DARK, Typeface.NORMAL), matchTop(dp(2)));
            }
            String statusLabel = "pending".equals(status) ? "In attesa di rete/server" : ("uploading".equals(status) ? "Caricamento in corso" : "Fallito");
            row.addView(text(fileCount + " file · " + statusLabel, 11, "failed".equals(status) ? DANGER : MUTED, Typeface.NORMAL), matchTop(dp(3)));
            if (item.error != null && !item.error.isEmpty()) {
                row.addView(text(item.error, 11, DANGER, Typeface.NORMAL), matchTop(dp(3)));
            }

            if (!"uploading".equals(status)) {
                LinearLayout actions = new LinearLayout(this);
                actions.setOrientation(LinearLayout.HORIZONTAL);
                actions.setPadding(0, dp(6), 0, 0);
                if ("failed".equals(status)) {
                    Button retry = smallButton("Riprova");
                    retry.setOnClickListener(view -> {
                        UploadQueueStore.retryItem(this, id);
                        refreshQueueStatus();
                        if (serverNetworkAllowed(false)) UploadScheduler.schedule(this);
                    });
                    actions.addView(retry);
                }
                Button delete = smallButton("Elimina");
                LinearLayout.LayoutParams deleteParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                if ("failed".equals(status)) deleteParams.setMarginStart(dp(8));
                delete.setOnClickListener(view -> {
                    UploadQueueStore.deleteItem(this, id);
                    refreshQueueStatus();
                });
                actions.addView(delete, deleteParams);
                row.addView(actions);
            }
            queueItemsContainer.addView(row, matchTop(dp(8)));
        }
    }

    private void testServerConnection() {
        if (!serverNetworkAllowed(true)) {
            if (serverTestStatus != null) serverTestStatus.setText("Connessione bloccata dal controllo rete.");
            return;
        }
        if (serverTestStatus != null) serverTestStatus.setText("Verifica connessione…");
        executor.execute(() -> {
            try {
                ApiResponse response = api.get("/api/health");
                runOnUiThread(() -> {
                    if (response.isOk()) {
                        TeoModels.HealthStatus health = TeoJsonParser.parseHealth(response.body);
                        if (health.isHealthy()) {
                            StringBuilder sb = new StringBuilder("Server Teo raggiungibile · HTTP ").append(response.code);
                            if (!health.version.isEmpty()) sb.append(" · v").append(health.version);
                            if (!health.visionModel.isEmpty()) sb.append(" · ").append(health.visionModel);
                            serverTestStatus.setText(sb.toString());
                            serverTestStatus.setTextColor(SUCCESS);
                        } else {
                            serverTestStatus.setText("Risposta non valida da /api/health (HTTP " + response.code + ")");
                            serverTestStatus.setTextColor(WARNING);
                        }
                    } else {
                        serverTestStatus.setText("Server risponde HTTP " + response.code + ": " + response.errorMessage());
                        serverTestStatus.setTextColor(DANGER);
                    }
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    serverTestStatus.setText("Connessione fallita: " + safeMessage(error));
                    serverTestStatus.setTextColor(DANGER);
                });
            }
        });
    }

    private void saveServerAndConnect() {
        String value = serverUrlInput.getText().toString().trim();
        if (value.isEmpty()) {
            toast("Inserisci l'URL del server.");
            return;
        }
        api.setBaseUrl(value);
        api.clearCookie();
        prefs.edit()
            .putString("server_url", api.getBaseUrl())
            .remove("session_cookie")
            .apply();
        serverUrlInput.setText(api.getBaseUrl());
        checkServerAndAuth();
    }

    private void checkServerAndAuth() {
        if (!serverNetworkAllowed(true)) return;
        uploadStatus.setText("Connessione al server…");
        executor.execute(() -> {
            try {
                ApiResponse response = api.get("/api/auth/status");
                if (!response.isOk()) throw new IOException(response.errorMessage());
                TeoModels.AuthStatus status = TeoJsonParser.parseAuthStatus(response.body);
                passwordRequired = status.passwordRequired;
                authenticated = status.authenticated;
                runOnUiThread(() -> {
                    uploadStatus.setText(authenticated ? "Server connesso." : "Server connesso, accesso richiesto.");
                    loginCard.setVisibility(passwordRequired && !authenticated ? View.VISIBLE : View.GONE);
                    if (passwordRequired && !authenticated) selectTab(TAB_SETTINGS);
                    if (authenticated) {
                        loadJobs(true);
                        fetchServerCourses();
                        if (UploadQueueStore.pendingCount(MainActivity.this) > 0) UploadScheduler.schedule(MainActivity.this);
                        refreshQueueStatus();
                    }
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    uploadStatus.setText("Server non raggiungibile: " + safeMessage(error));
                    toast("Controlla l'URL del server e la rete.");
                });
            }
        });
    }

    private void login() {
        if (!serverNetworkAllowed(true)) return;
        String password = passwordInput.getText().toString();
        if (password.isEmpty()) {
            toast("Inserisci la password.");
            return;
        }
        executor.execute(() -> {
            try {
                ApiResponse response = api.postJson("/api/login", TeoJsonParser.buildLoginPayload(password));
                if (!response.isOk()) throw new IOException(response.errorMessage());
                if (!api.getCookie().isEmpty()) {
                    prefs.edit().putString("session_cookie", api.getCookie()).apply();
                }
                runOnUiThread(() -> {
                    passwordInput.setText("");
                    loginCard.setVisibility(View.GONE);
                    authenticated = true;
                    toast("Accesso effettuato.");
                    checkServerAndAuth();
                    UploadScheduler.schedule(MainActivity.this);
                });
            } catch (Exception error) {
                runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private void pickImages() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"image/*", "application/pdf"});
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        try {
            startActivityForResult(intent, REQUEST_PICK_IMAGES);
        } catch (ActivityNotFoundException error) {
            toast("Nessuna app per scegliere file disponibile.");
        }
    }

    private void pickPdf() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("application/pdf");
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        try {
            startActivityForResult(intent, REQUEST_PICK_PDF);
        } catch (ActivityNotFoundException error) {
            toast("Nessuna app per scegliere PDF disponibile.");
        }
    }

    private void takePhoto() {
        Intent intent = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
        try {
            ContentValues values = new ContentValues();
            values.put(MediaStore.Images.Media.DISPLAY_NAME, "teo_" + System.currentTimeMillis() + ".jpg");
            values.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
            cameraOutputUri = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values);
            if (cameraOutputUri == null) throw new IOException("Impossibile creare il file della fotocamera.");
            creatingCameraFile = true;
            intent.putExtra(MediaStore.EXTRA_OUTPUT, cameraOutputUri);
            startActivityForResult(intent, REQUEST_CAMERA);
        } catch (ActivityNotFoundException error) {
            cleanupCameraUri();
            toast("Nessuna fotocamera disponibile.");
        } catch (Exception error) {
            cleanupCameraUri();
            toast(safeMessage(error));
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQUEST_CAMERA) {
            if (resultCode == RESULT_OK && cameraOutputUri != null) {
                addSelectedUri(cameraOutputUri);
            } else {
                cleanupCameraUri();
            }
            cameraOutputUri = null;
            creatingCameraFile = false;
            return;
        }
        if ((requestCode == REQUEST_PICK_IMAGES || requestCode == REQUEST_PICK_PDF) && resultCode == RESULT_OK && data != null) {
            List<Uri> picked = new ArrayList<>();
            if (data.getClipData() != null) {
                for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                    Uri uri = data.getClipData().getItemAt(i).getUri();
                    if (uri != null) picked.add(uri);
                }
            } else if (data.getData() != null) {
                picked.add(data.getData());
            }
            if (picked.isEmpty()) {
                toast(requestCode == REQUEST_PICK_PDF ? "Nessun PDF selezionato." : "Nessun file selezionato.");
            } else {
                addSelectedUris(picked);
            }
        }
    }

    private void addSelectedUri(Uri uri) {
        if (uri == null) return;
        List<Uri> single = new ArrayList<>();
        single.add(uri);
        addSelectedUris(single);
    }

    private void addSelectedUris(List<Uri> uris) {
        if (uris == null || uris.isEmpty()) return;
        ContentResolver resolver = getContentResolver();
        int added = 0;
        for (Uri uri : uris) {
            if (uri == null) continue;
            if (selectedFiles.size() >= MAX_SELECTED_IMAGES) {
                toast("Puoi caricare al massimo " + MAX_SELECTED_IMAGES + " file per volta.");
                break;
            }
            String mime = resolver.getType(uri);
            String name = ApiClient.displayName(resolver, uri);
            boolean pdf = "application/pdf".equalsIgnoreCase(mime) || (name != null && name.toLowerCase(Locale.ITALY).endsWith(".pdf"));
            if (mime != null && !mime.startsWith("image/") && !pdf) {
                toast("Formato non supportato: " + name);
                continue;
            }
            selectedFiles.add(new UploadPart(uri, pdf ? "application/pdf" : (mime == null ? "image/jpeg" : mime), name));
            added += 1;
        }
        if (added > 0) renderSelectedFiles();
    }

    private void cleanupCameraUri() {
        if (cameraOutputUri == null) return;
        try {
            getContentResolver().delete(cameraOutputUri, null, null);
        } catch (Exception ignored) {
        }
        cameraOutputUri = null;
    }

    private void chooseDate() {
        Calendar calendar = Calendar.getInstance();
        String current = dateInput.getText().toString().trim();
        try {
            Date parsed = new SimpleDateFormat("yyyy-MM-dd", Locale.ITALY).parse(current);
            if (parsed != null) calendar.setTime(parsed);
        } catch (Exception ignored) {
        }
        DatePickerDialog dialog = new DatePickerDialog(this, (view, year, month, day) -> {
            dateInput.setText(String.format(Locale.ITALY, "%04d-%02d-%02d", year, month + 1, day));
        }, calendar.get(Calendar.YEAR), calendar.get(Calendar.MONTH), calendar.get(Calendar.DAY_OF_MONTH));
        dialog.show();
    }

    private void uploadNotes() {
        if (selectedFiles.isEmpty()) {
            toast("Seleziona almeno una foto o un PDF degli appunti.");
            return;
        }
        if (!authenticated && passwordRequired) {
            toast("Accedi prima di mettere gli appunti in coda.");
            loginCard.setVisibility(View.VISIBLE);
            return;
        }

        List<UploadPart> files = new ArrayList<>(selectedFiles);
        TeoModels.CourseItem selectedCourse = getSelectedCourseItem();
        TeoModels.LessonItem selectedLesson = getSelectedLessonItem();
        String courseId = selectedCourse == null ? "" : selectedCourse.id;
        String courseName = selectedCourse == null ? "" : selectedCourse.name;
        String lessonId = selectedLesson == null ? "" : selectedLesson.id;
        String lessonTitle = selectedLesson == null ? "" : selectedLesson.displayLabel();
        String lessonDate = dateInput.getText().toString().trim();
        String title = titleInput.getText().toString().trim();
        String tags = tagsInput.getText().toString().trim();
        String userNotes = notesInput.getText().toString().trim();
        String queueId = UUID.randomUUID().toString();

        uploadButton.setEnabled(false);
        uploadProgress.setVisibility(View.VISIBLE);
        uploadStatus.setText("Preparazione e salvataggio locale di " + files.size() + " file…");

        executor.execute(() -> {
            try {
                List<Uri> uris = new ArrayList<>();
                for (UploadPart file : files) uris.add(file.uri);
                List<PreparedImage> prepared = ImagePreparer.prepare(MainActivity.this, uris, queueId);

                TeoModels.UploadQueueItem item = new TeoModels.UploadQueueItem();
                item.courseId = courseId;
                item.course = courseName;
                item.lessonId = lessonId;
                item.lessonTitle = lessonTitle;
                item.lessonDate = lessonDate;
                item.title = title;
                item.tags = tags;
                item.userNotes = userNotes;
                for (PreparedImage image : prepared) {
                    item.files.add(new TeoModels.UploadQueueFile(
                        image.file.getAbsolutePath(),
                        image.fileName,
                        image.mimeType
                    ));
                }

                UploadQueueStore.enqueue(MainActivity.this, item);
                UploadScheduler.schedule(MainActivity.this);
                runOnUiThread(() -> {
                    selectedFiles.clear();
                    renderSelectedFiles();
                    if (lessonSpinner != null) lessonSpinner.setSelection(0);
                    dateInput.setText("");
                    titleInput.setText("");
                    tagsInput.setText("");
                    notesInput.setText("");
                    uploadStatus.setText("File salvati nella coda locale. Il caricamento partirà automaticamente appena il server sarà raggiungibile.");
                    refreshQueueStatus();
                    toast("File aggiunti alla coda: verranno caricati appena possibile.");
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    uploadStatus.setText("Errore: " + safeMessage(error));
                    toast(safeMessage(error));
                });
            } finally {
                runOnUiThread(() -> {
                    uploadButton.setEnabled(true);
                    uploadProgress.setVisibility(View.GONE);
                });
            }
        });
    }

    private void loadJobs(boolean silent) {
        if (!authenticated && passwordRequired) return;
        if (!serverNetworkAllowed(!silent)) return;
        executor.execute(() -> {
            try {
                ApiResponse response = api.get("/api/jobs?limit=30");
                if (response.code == 401) {
                    runOnUiThread(() -> {
                        authenticated = false;
                        loginCard.setVisibility(View.VISIBLE);
                    });
                    return;
                }
                if (!response.isOk()) throw new IOException(response.errorMessage());
                List<TeoModels.JobSummary> jobs = TeoJsonParser.parseJobsListResponse(response.body);
                runOnUiThread(() -> renderJobs(jobs));
            } catch (Exception error) {
                if (!silent) runOnUiThread(() -> toast(safeMessage(error)));
                runOnUiThread(() -> historyStatus.setText("Storico non disponibile: " + safeMessage(error)));
            }
        });
    }

    private void renderJobs(List<TeoModels.JobSummary> jobs) {
        historyContainer.removeAllViews();
        historyStatus.setText(jobs == null || jobs.isEmpty() ? "Nessuna elaborazione. Carica i tuoi primi appunti." : jobs.size() + " elaborazioni");
        if (jobs == null) return;

        for (TeoModels.JobSummary job : jobs) {
            if (job == null) continue;
            LinearLayout row = card();
            row.setPadding(dp(15), dp(14), dp(15), dp(14));
            row.setClickable(true);
            row.setFocusable(true);

            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);

            String jobTitle = firstNonEmpty(job.title, job.courseName, "Elaborazione senza titolo");
            TextView name = text(jobTitle, 16, TEXT, Typeface.BOLD);
            top.addView(name, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            TextView badge = badge(statusLabel(job.status), statusColor(job.status), statusBackground(job.status));
            top.addView(badge);
            row.addView(top);

            String meta = (job.courseName.isEmpty() ? "Corso non indicato" : job.courseName)
                + (job.lessonDate.isEmpty() ? "" : " · " + job.lessonDate)
                + (job.noteCount > 1 ? " · " + job.noteCount + " note" : "")
                + (!job.targetLessonId.isEmpty() ? " · allegato a lezione" : "");
            row.addView(text(meta, 12, MUTED, Typeface.NORMAL), matchTop(dp(5)));
            if (!job.error.isEmpty()) row.addView(text(job.error, 12, DANGER, Typeface.NORMAL), matchTop(dp(5)));

            final String id = job.id;
            row.setOnClickListener(view -> openJob(id));
            historyContainer.addView(row, matchTop(dp(9)));
        }
    }

    private void openJob(String jobId) {
        if (jobId == null || jobId.isEmpty()) return;
        if (!serverNetworkAllowed(true)) return;
        toast("Caricamento dettaglio…");
        executor.execute(() -> {
            try {
                ApiResponse response = api.get("/api/jobs/" + jobId);
                if (response.code == 401) {
                    runOnUiThread(() -> {
                        authenticated = false;
                        loginCard.setVisibility(View.VISIBLE);
                    });
                    return;
                }
                if (!response.isOk()) throw new IOException(response.errorMessage());
                TeoModels.JobDetail job = TeoJsonParser.parseJobDetailResponse(response.body);
                if (job == null) throw new IOException("Risposta dettaglio job non valida.");
                runOnUiThread(() -> showJobDialog(job));
            } catch (Exception error) {
                runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private void showJobDialog(TeoModels.JobDetail job) {
        if (activeJobDialog != null && activeJobDialog.isShowing()) {
            activeJobDialog.dismiss();
        }
        String id = job.id;
        String status = job.status;
        boolean multiNote = job.notes.size() > 1;
        String title = firstNonEmpty(job.title, job.courseName, "Dettaglio elaborazione");

        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(20), dp(12), dp(20), dp(12));

        TextView statusView = badge(statusLabel(status), statusColor(status), statusBackground(status));
        content.addView(statusView);

        content.addView(text(firstNonEmpty(job.courseName, "Corso non indicato"), 16, TEXT, Typeface.BOLD), matchTop(dp(10)));
        content.addView(text("Data: " + (job.lessonDate.isEmpty() ? "non indicata" : job.lessonDate), 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        if (!job.targetLessonId.isEmpty()) {
            content.addView(text("Destinazione: lezione esistente", 12, PRIMARY_DARK, Typeface.BOLD), matchTop(dp(4)));
        }
        if (!job.aiUsageSummary.isEmpty()) {
            content.addView(text(job.aiUsageSummary, 11, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        }
        if (!job.imageSummary.isEmpty()) {
            content.addView(text(job.imageSummary, 11, MUTED, Typeface.NORMAL), matchTop(dp(2)));
        }
        if (job.figureCount > 0) {
            content.addView(text("Figure ritagliate: " + job.figureCount, 11, MUTED, Typeface.NORMAL), matchTop(dp(2)));
        }
        if (!job.pdfSummary.isEmpty()) {
            content.addView(text(job.pdfSummary, 11, MUTED, Typeface.NORMAL), matchTop(dp(2)));
        }

        if (!job.error.isEmpty()) {
            TextView errorView = text(job.error, 13, DANGER, Typeface.NORMAL);
            errorView.setBackgroundColor(withAlpha(DANGER, 32));
            errorView.setPadding(dp(10), dp(10), dp(10), dp(10));
            content.addView(errorView, matchTop(dp(10)));
        }

        if (!job.warnings.isEmpty()) {
            StringBuilder warningText = new StringBuilder("Da verificare:\n");
            for (String w : job.warnings) warningText.append("• ").append(w).append("\n");
            TextView warningView = text(warningText.toString().trim(), 12, WARNING, Typeface.NORMAL);
            warningView.setBackgroundColor(withAlpha(WARNING, 34));
            warningView.setPadding(dp(10), dp(10), dp(10), dp(10));
            content.addView(warningView, matchTop(dp(10)));
        }

        if (!job.links.isEmpty()) {
            StringBuilder linkText = new StringBuilder("Wikilink verificati:\n");
            for (TeoModels.JobLink link : job.links) {
                linkText.append("[[").append(link.target).append("]]")
                    .append(link.exists ? "" : " · da creare")
                    .append("\n");
            }
            content.addView(text(linkText.toString().trim(), 13, PRIMARY_DARK, Typeface.NORMAL), matchTop(dp(10)));
        }

        if (!job.vaultPaths.isEmpty()) {
            StringBuilder pathsText = new StringBuilder("Percorsi salvati nel vault:\n");
            for (String p : job.vaultPaths) pathsText.append("• ").append(p).append("\n");
            content.addView(text(pathsText.toString().trim(), 11, SUCCESS, Typeface.NORMAL), matchTop(dp(8)));
        }

        final List<EditText> noteEditors = new ArrayList<>();
        EditText singleEditor = null;

        if (multiNote) {
            content.addView(text(job.notes.size() + " note separate", 15, TEXT, Typeface.BOLD), matchTop(dp(14)));
            content.addView(text("Il materiale è stato diviso per argomenti. Puoi modificare ogni nota prima del salvataggio.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));
            for (int i = 0; i < job.notes.size(); i++) {
                TeoModels.JobNote note = job.notes.get(i);
                content.addView(text((i + 1) + ". " + note.title, 14, TEXT, Typeface.BOLD), matchTop(dp(10)));
                if (!note.summary.isEmpty()) {
                    content.addView(text(note.summary, 12, MUTED, Typeface.NORMAL), matchTop(dp(3)));
                }
                if ("completed".equals(status)) {
                    EditText noteEditor = markdownEditor(note.markdown, 8, dp(200));
                    content.addView(noteEditor, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(200)));
                    noteEditors.add(noteEditor);
                } else if (!note.markdown.isEmpty()) {
                    TextView preview = text(simpleMarkdownPreview(note.markdown), 12, TEXT, Typeface.NORMAL);
                    preview.setBackgroundColor(SURFACE_ALT);
                    preview.setPadding(dp(10), dp(8), dp(10), dp(8));
                    content.addView(preview, matchTop(dp(6)));
                }
            }
        } else {
            String singleMarkdown = !job.markdown.isEmpty()
                ? job.markdown
                : (job.notes.isEmpty() ? "" : job.notes.get(0).markdown);
            if (!singleMarkdown.isEmpty()) {
                content.addView(text("Markdown modificabile", 13, TEXT, Typeface.BOLD), matchTop(dp(14)));
                singleEditor = markdownEditor(singleMarkdown, 12, dp(300));
                singleEditor.setEnabled("completed".equals(status));
                content.addView(singleEditor, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(300)));

                content.addView(text("Anteprima", 13, TEXT, Typeface.BOLD), matchTop(dp(12)));
                TextView preview = text(simpleMarkdownPreview(singleMarkdown), 13, TEXT, Typeface.NORMAL);
                preview.setBackgroundColor(SURFACE_ALT);
                preview.setPadding(dp(10), dp(10), dp(10), dp(10));
                content.addView(preview, matchTop(dp(6)));
            }
        }

        if (!"processing".equals(status)) {
            Button deleteActivity = smallButton("Rimuovi attività dalla cronologia");
            deleteActivity.setTextColor(DANGER);
            deleteActivity.setOnClickListener(view -> confirmDeleteActivity(id));
            content.addView(deleteActivity, matchTop(dp(16)));
        }

        ScrollView dialogScroll = new ScrollView(this);
        dialogScroll.addView(content);

        AlertDialog.Builder builder = new AlertDialog.Builder(this)
            .setTitle(title)
            .setView(dialogScroll)
            .setNegativeButton("Chiudi", null);

        final EditText singleEditorFinal = singleEditor;
        if ("failed".equals(status)) {
            builder.setPositiveButton("Riprova", (dialog, which) -> retryJob(id));
        } else if ("completed".equals(status)) {
            builder.setPositiveButton("Salva nel vault", (dialog, which) -> saveJobToVault(job, singleEditorFinal, noteEditors));
            if (singleEditorFinal != null || !noteEditors.isEmpty()) {
                builder.setNeutralButton("Salva modifiche", (dialog, which) -> saveMarkdown(job, singleEditorFinal, noteEditors));
            }
        }

        activeJobDialog = builder.show();
    }

    private EditText markdownEditor(String initialText, int minLines, int heightPx) {
        EditText editor = new EditText(this);
        editor.setText(initialText);
        editor.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        editor.setTextColor(TEXT);
        editor.setTypeface(Typeface.MONOSPACE);
        editor.setGravity(Gravity.TOP);
        editor.setMinLines(minLines);
        editor.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        editor.setBackgroundColor(SURFACE_ALT);
        editor.setPadding(dp(10), dp(10), dp(10), dp(10));
        return editor;
    }

    private String buildMarkdownUpdateJson(TeoModels.JobDetail job, EditText singleEditor, List<EditText> noteEditors) {
        if (job.notes.size() > 1 && noteEditors != null && noteEditors.size() == job.notes.size()) {
            List<TeoModels.JobNote> updatedNotes = new ArrayList<>();
            for (int i = 0; i < job.notes.size(); i += 1) {
                TeoModels.JobNote orig = job.notes.get(i);
                String md = noteEditors.get(i).getText().toString();
                updatedNotes.add(new TeoModels.JobNote(orig.title, orig.summary, md));
            }
            return TeoJsonParser.buildUpdateMarkdownPayload(null, updatedNotes);
        }
        String singleMd = singleEditor == null ? "" : singleEditor.getText().toString();
        return TeoJsonParser.buildUpdateMarkdownPayload(singleMd, null);
    }

    private void saveMarkdown(TeoModels.JobDetail job, EditText singleEditor, List<EditText> noteEditors) {
        if (singleEditor == null && (noteEditors == null || noteEditors.isEmpty())) return;
        if (!serverNetworkAllowed(true)) return;
        String payload = buildMarkdownUpdateJson(job, singleEditor, noteEditors);
        executor.execute(() -> {
            try {
                ApiResponse response = api.putJson("/api/jobs/" + job.id + "/markdown", payload);
                if (!response.isOk()) throw new IOException(response.errorMessage());
                runOnUiThread(() -> toast("Modifiche al Markdown salvate."));
            } catch (Exception error) {
                runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private void saveJobToVault(TeoModels.JobDetail job, EditText singleEditor, List<EditText> noteEditors) {
        if (!serverNetworkAllowed(true)) return;
        final boolean hasEditableContent = singleEditor != null || (noteEditors != null && !noteEditors.isEmpty());
        final String updatePayload = hasEditableContent ? buildMarkdownUpdateJson(job, singleEditor, noteEditors) : null;
        final String savePayload = TeoJsonParser.buildSaveToVaultPayload(job.courseId, job.targetLessonId);
        executor.execute(() -> {
            try {
                if (updatePayload != null) {
                    ApiResponse update = api.putJson("/api/jobs/" + job.id + "/markdown", updatePayload);
                    if (!update.isOk()) throw new IOException(update.errorMessage());
                }
                ApiResponse response = api.postJson("/api/jobs/" + job.id + "/save-to-vault", savePayload);
                if (!response.isOk()) throw new IOException(response.errorMessage());
                TeoModels.SaveVaultResult result = TeoJsonParser.parseSaveVaultResponse(response.body);
                String message = result.message;
                if (message.isEmpty()) {
                    message = result.vaultPaths.size() > 1
                        ? result.vaultPaths.size() + " note salvate nel vault."
                        : "Nota salvata nel vault.";
                }
                final String finalMessage = message;
                runOnUiThread(() -> {
                    toast(finalMessage);
                    if (activeJobDialog != null) {
                        activeJobDialog.dismiss();
                        activeJobDialog = null;
                    }
                    loadJobs(true);
                    refreshQueueStatus();
                });
            } catch (Exception error) {
                runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private void confirmDeleteActivity(String jobId) {
        new AlertDialog.Builder(this)
            .setTitle("Rimuovere l'attività dalla cronologia?")
            .setMessage("Se l'attività non è ancora stata salvata, verranno eliminati dal server anche i file caricati, la nota temporanea e i dati di elaborazione. Le note e le figure già presenti nel vault Obsidian NON verranno cancellate.")
            .setNegativeButton("Annulla", null)
            .setPositiveButton("Rimuovi", (dialog, which) -> deleteActivity(jobId))
            .show();
    }

    private void deleteActivity(String jobId) {
        if (!serverNetworkAllowed(true)) return;
        executor.execute(() -> {
            try {
                ApiResponse response = api.delete("/api/jobs/" + jobId);
                if (!response.isOk()) throw new IOException(response.errorMessage());
                runOnUiThread(() -> {
                    toast("Attività rimossa. Le note nel vault sono state conservate.");
                    if (activeJobDialog != null) {
                        activeJobDialog.dismiss();
                        activeJobDialog = null;
                    }
                    loadJobs(true);
                    refreshQueueStatus();
                });
            } catch (Exception error) {
                runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private void retryJob(String jobId) {
        if (!serverNetworkAllowed(true)) return;
        executor.execute(() -> {
            try {
                ApiResponse response = api.postJson("/api/jobs/" + jobId + "/retry", "{}");
                if (!response.isOk()) throw new IOException(response.errorMessage());
                runOnUiThread(() -> {
                    toast("Elaborazione riavviata.");
                    loadJobs(true);
                });
            } catch (Exception error) {
                runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private LinearLayout card() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(16), dp(16), dp(16), dp(16));
        GradientDrawable background = new GradientDrawable();
        background.setColor(SURFACE);
        background.setCornerRadius(dp(18));
        background.setStroke(dp(1), BORDER);
        layout.setBackground(background);
        layout.setElevation(dp(2));
        return layout;
    }

    private LinearLayout field(String label, EditText input) {
        LinearLayout field = new LinearLayout(this);
        field.setOrientation(LinearLayout.VERTICAL);
        TextView labelView = text(label, 12, MUTED, Typeface.BOLD);
        field.addView(labelView);
        field.addView(input, matchTop(dp(6)));
        return field;
    }

    private EditText editText(String hint, int inputType) {
        EditText input = new EditText(this);
        input.setHint(hint);
        input.setTextColor(TEXT);
        input.setHintTextColor(MUTED);
        input.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        input.setInputType(inputType);
        input.setSingleLine(!((inputType & InputType.TYPE_TEXT_FLAG_MULTI_LINE) != 0));
        input.setBackgroundColor(INPUT_BG);
        input.setPadding(dp(11), dp(10), dp(11), dp(10));
        return input;
    }

    private TextView text(String value, int sizeSp, int color, int style) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp);
        view.setTextColor(color);
        view.setTypeface(Typeface.create("sans-serif", style));
        view.setLineSpacing(dp(1), 1f);
        return view;
    }

    private TextView badge(String label, int color, int background) {
        TextView view = text(label, 11, color, Typeface.BOLD);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(background);
        bg.setCornerRadius(dp(20));
        view.setBackground(bg);
        view.setPadding(dp(9), dp(5), dp(9), dp(5));
        return view;
    }

    private Button primaryButton(String label) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextColor(ON_PRIMARY);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        button.setTypeface(Typeface.DEFAULT_BOLD);
        button.setBackgroundTintList(ColorStateList.valueOf(PRIMARY));
        button.setMinHeight(dp(48));
        return button;
    }

    private Button secondaryButton(String label) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextColor(PRIMARY_DARK);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        button.setTypeface(Typeface.DEFAULT_BOLD);
        button.setBackgroundTintList(ColorStateList.valueOf(withAlpha(PRIMARY, 36)));
        button.setMinHeight(dp(46));
        return button;
    }

    private Button smallButton(String label) {
        Button button = secondaryButton(label);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        button.setMinHeight(dp(38));
        button.setPadding(dp(12), dp(4), dp(12), dp(4));
        return button;
    }

    private String statusLabel(String status) {
        switch (status) {
            case "uploaded": return "In attesa";
            case "processing": return "Elaborazione";
            case "completed": return "Completato";
            case "saved": return "Salvato";
            case "cancelled": return "Annullato";
            case "failed": return "Fallito";
            default: return status;
        }
    }

    private int statusColor(String status) {
        switch (status) {
            case "completed":
            case "saved":
                return SUCCESS;
            case "processing":
                return WARNING;
            case "failed":
                return DANGER;
            default:
                return MUTED;
        }
    }

    private int statusBackground(String status) {
        switch (status) {
            case "completed":
            case "saved":
                return withAlpha(SUCCESS, 34);
            case "processing":
                return withAlpha(WARNING, 34);
            case "failed":
                return withAlpha(DANGER, 34);
            default:
                return withAlpha(MUTED, 28);
        }
    }

    private LinearLayout.LayoutParams matchTop(int topMargin) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = topMargin;
        return params;
    }

    private LinearLayout.LayoutParams weighted() {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
    }

    private LinearLayout.LayoutParams weightedWithStart(int startMargin) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        params.setMarginStart(startMargin);
        return params;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show();
    }

    private String safeMessage(Exception error) {
        String message = error.getMessage();
        return message == null || message.trim().isEmpty() ? "Errore sconosciuto." : message;
    }

    private String simpleMarkdownPreview(String markdown) {
        String value = String.valueOf(markdown);
        value = value.replaceFirst("(?s)^---\\s*.*?\\n---\\s*", "");
        value = value.replaceAll("(?m)^#{1,6}\\s*", "");
        value = value.replaceAll("(?m)^[-*]\\s+", "• ");
        value = value.replaceAll("\\[\\[([^\\]|#]+)(?:\\|[^\\]]+)?\\]\\]", "$1");
        value = value.replace("**", "").replace("__", "").replace("`", "");
        value = value.replaceAll("\n{3,}", "\n\n");
        return value.trim().isEmpty() ? "Anteprima non disponibile." : value.trim();
    }

    private String firstNonEmpty(String... values) {
        for (String value : values) {
            if (value != null && !value.trim().isEmpty()) return value;
        }
        return "";
    }
}

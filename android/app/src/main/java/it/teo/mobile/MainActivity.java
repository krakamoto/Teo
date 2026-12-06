package it.teo.mobile;

import android.Manifest;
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
import android.view.MenuItem;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import androidx.appcompat.app.AlertDialog;
import androidx.appcompat.app.AppCompatActivity;
import androidx.appcompat.app.AppCompatDelegate;

import com.google.android.material.appbar.MaterialToolbar;
import com.google.android.material.badge.BadgeDrawable;
import com.google.android.material.bottomnavigation.BottomNavigationView;
import com.google.android.material.button.MaterialButton;
import com.google.android.material.card.MaterialCardView;
import com.google.android.material.chip.Chip;
import com.google.android.material.color.DynamicColors;
import com.google.android.material.color.MaterialColors;
import com.google.android.material.dialog.MaterialAlertDialogBuilder;
import com.google.android.material.materialswitch.MaterialSwitch;
import com.google.android.material.progressindicator.LinearProgressIndicator;
import com.google.android.material.textfield.MaterialAutoCompleteTextView;
import com.google.android.material.textfield.TextInputEditText;
import com.google.android.material.textfield.TextInputLayout;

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
import java.util.concurrent.RejectedExecutionException;

public class MainActivity extends AppCompatActivity {
    private static final String PREFS = "teo";
    private static final String DEFAULT_SERVER_URL = "http://10.0.2.2:8765";
    private static final String KEY_COURSES_JSON = "teo_courses_json";
    private static final String KEY_SELECTED_COURSE_ID = "selected_course_id";
    private static final String KEY_SELECTED_COURSE_NAME = "selected_course";
    private static final String KEY_HIDDEN_COURSES = "hidden_courses_json";
    private static final String KEY_LESSONS_CACHE_PREFIX = "lessons_cache_";
    private static final String KEY_MODELS_CACHE = "teo_models_cache_json";
    private static final String KEY_SERVER_VISION_MODEL = "server_vision_model";
    private static final String KEY_UPLOAD_MODEL_OVERRIDE = "upload_model_override";
    private static final String KEY_DYNAMIC_COLORS = "dynamic_colors_v2";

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
    private int ACCENT_CYAN;
    private int ACCENT_CORAL;

    private final List<UploadPart> selectedFiles = new ArrayList<>();
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler handler = new Handler(Looper.getMainLooper());

    private SharedPreferences prefs;
    private ApiClient api;
    private FrameLayout tabContentFrame;
    private final List<View> tabViews = new ArrayList<>();
    private MaterialToolbar topToolbar;
    private BottomNavigationView bottomNav;
    private TextView topStatusView;
    private Chip topNetworkChip;
    private int currentTab = TAB_UPLOAD;
    private Uri cameraOutputUri;

    private EditText serverUrlInput;
    private EditText certPinInput;
    private EditText passwordInput;
    private MaterialAutoCompleteTextView courseDropdown;
    private ArrayAdapter<TeoModels.CourseItem> courseAdapter;
    private final List<TeoModels.CourseItem> courses = new ArrayList<>();
    private int selectedCoursePos = 0;
    private MaterialAutoCompleteTextView lessonDropdown;
    private ArrayAdapter<TeoModels.LessonItem> lessonAdapter;
    private final List<TeoModels.LessonItem> lessons = new ArrayList<>();
    private int selectedLessonPos = 0;
    private String activeLessonCourseId = "";

    private MaterialAutoCompleteTextView uploadModelDropdown;
    private ArrayAdapter<TeoModels.AiModelItem> uploadModelAdapter;
    private final List<TeoModels.AiModelItem> uploadModels = new ArrayList<>();
    private String selectedUploadModelId = "";

    private MaterialAutoCompleteTextView settingsModelDropdown;
    private ArrayAdapter<TeoModels.AiModelItem> settingsModelAdapter;
    private final List<TeoModels.AiModelItem> settingsModels = new ArrayList<>();
    private String serverDefaultVisionModel = "";

    private EditText dateInput;
    private EditText titleInput;
    private EditText tagsInput;
    private EditText notesInput;
    private LinearLayout loginCard;
    private LinearLayout selectedContainer;
    private TextView selectedCountBadge;
    private LinearLayout quotaContainer;
    private TextView quotaStatusView;
    private Button refreshQuotaBtn;
    private volatile boolean destroyed;
    private LinearLayout historyContainer;
    private TextView historyStatus;
    private LinearProgressIndicator activityProgress;
    private TextView uploadStatus;
    private Button uploadButton;
    private LinearProgressIndicator uploadProgress;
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
    private LinearProgressIndicator queueProgress;
    private Button queueRetryButton;
    private BroadcastReceiver queueReceiver;
    private ConnectivityManager connectivityManager;
    private ConnectivityManager.NetworkCallback networkCallback;
    private boolean passwordRequired;
    private boolean authenticated = true;
    private boolean creatingCameraFile;
    private boolean updatingBottomNav = false;

    private final Runnable pollRunnable = new Runnable() {
        @Override
        public void run() {
            if (!destroyed && currentTab == TAB_ACTIVITY) {
                loadJobs(true);
            }
            if (!destroyed) {
                handler.postDelayed(this, 6000);
            }
        }
    };

    private boolean isActivityAlive() {
        return !destroyed && !isFinishing() && !isDestroyed();
    }

    private void runAsync(Runnable task) {
        if (destroyed || executor.isShutdown()) return;
        try {
            executor.execute(task);
        } catch (RejectedExecutionException ignored) {
        }
    }

    private void runOnUiIfAlive(Runnable task) {
        runOnUiThread(() -> {
            if (!isActivityAlive()) return;
            task.run();
        });
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String savedTheme = prefs.getString("theme_mode", "system");
        if ("dark".equals(savedTheme)) {
            AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_YES);
        } else if ("light".equals(savedTheme)) {
            AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_NO);
        } else {
            AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM);
        }
        setTheme(R.style.Theme_Teo);
        if (prefs.getBoolean(KEY_DYNAMIC_COLORS, false)) {
            DynamicColors.applyToActivityIfAvailable(this);
        }
        super.onCreate(savedInstanceState);
        applyPalette();
        api = new ApiClient(prefs.getString("server_url", DEFAULT_SERVER_URL));
        api.setCookie(prefs.getString("session_cookie", ""));
        api.setCertificatePin(prefs.getString("server_cert_pin", ""));
        UploadQueueStore.requeueUploading(this);
        buildUi();
        loadCachedModels();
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
        destroyed = true;
        handler.removeCallbacks(pollRunnable);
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
        refresh.setOnClickListener(view -> {
            loadJobs(false);
            loadQuota(false);
        });
        historyHeader.addView(refresh);
        activityTab.addView(historyHeader);
        activityTab.addView(quotaCard(), matchTop(dp(12)));
        activityProgress = linearProgress();
        activityTab.addView(activityProgress, matchTop(dp(8)));
        historyStatus = text("", 12, MUTED, Typeface.NORMAL);
        activityTab.addView(historyStatus, matchTop(dp(6)));
        historyContainer = new LinearLayout(this);
        historyContainer.setOrientation(LinearLayout.VERTICAL);
        activityTab.addView(historyContainer, matchTop(dp(8)));

        LinearLayout settingsTab = createTabContent();
        settingsTab.addView(text("Impostazioni", 26, TEXT, Typeface.BOLD));
        settingsTab.addView(text("Modello Vision, server, sicurezza della rete e aspetto.", 13, MUTED, Typeface.NORMAL), matchTop(dp(4)));
        settingsTab.addView(modelSettingsCard(), matchTop(dp(14)));
        settingsTab.addView(networkCard(), matchTop(dp(12)));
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

    private View buildTopBar() {
        LinearLayout wrapper = new LinearLayout(this);
        wrapper.setOrientation(LinearLayout.VERTICAL);
        wrapper.setBackgroundColor(SURFACE);

        topToolbar = new MaterialToolbar(this);
        topToolbar.setBackgroundColor(SURFACE);
        topToolbar.setTitle("");

        LinearLayout brandRow = new LinearLayout(this);
        brandRow.setOrientation(LinearLayout.HORIZONTAL);
        brandRow.setGravity(Gravity.CENTER_VERTICAL);

        TextView mark = text("T", 18, Color.WHITE, Typeface.BOLD);
        mark.setGravity(Gravity.CENTER);
        GradientDrawable markBg = new GradientDrawable(
            GradientDrawable.Orientation.TL_BR,
            new int[] {PRIMARY, ACCENT_CYAN}
        );
        markBg.setCornerRadius(dp(11));
        mark.setBackground(markBg);
        brandRow.addView(mark, new LinearLayout.LayoutParams(dp(36), dp(36)));

        LinearLayout brandTitles = new LinearLayout(this);
        brandTitles.setOrientation(LinearLayout.VERTICAL);
        brandTitles.setPadding(dp(10), 0, 0, 0);
        brandTitles.addView(text("Teo", 19, TEXT, Typeface.BOLD));
        brandTitles.addView(text("Deep-Space Observatory", 11, ACCENT_CYAN, Typeface.BOLD));
        brandRow.addView(brandTitles);
        topToolbar.addView(brandRow);

        MenuItem settingsItem = topToolbar.getMenu().add(0, 1001, 0, "Impostazioni");
        settingsItem.setIcon(R.drawable.ic_settings);
        settingsItem.setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS);
        settingsItem.setContentDescription("Apri impostazioni");
        topToolbar.setOnMenuItemClickListener(item -> {
            if (item.getItemId() == 1001) {
                selectTab(TAB_SETTINGS);
                return true;
            }
            return false;
        });
        wrapper.addView(topToolbar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        LinearLayout statusRow = new LinearLayout(this);
        statusRow.setOrientation(LinearLayout.HORIZONTAL);
        statusRow.setGravity(Gravity.CENTER_VERTICAL);
        statusRow.setPadding(dp(16), 0, dp(16), dp(10));

        topNetworkChip = new Chip(this);
        topNetworkChip.setText("Verifica rete…");
        topNetworkChip.setClickable(true);
        topNetworkChip.setCheckable(false);
        topNetworkChip.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        topNetworkChip.setChipBackgroundColor(ColorStateList.valueOf(SURFACE_ALT));
        topNetworkChip.setTextColor(TEXT);
        topNetworkChip.setChipStrokeWidth(dp(1));
        topNetworkChip.setChipStrokeColor(ColorStateList.valueOf(BORDER));
        topNetworkChip.setOnClickListener(v -> selectTab(TAB_SETTINGS));
        statusRow.addView(topNetworkChip, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        topStatusView = text("", 11, MUTED, Typeface.NORMAL);
        topStatusView.setPadding(dp(10), 0, 0, 0);
        statusRow.addView(topStatusView, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        wrapper.addView(statusRow, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        View divider = new View(this);
        divider.setBackgroundColor(BORDER);
        wrapper.addView(divider, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1)));
        return wrapper;
    }

    private LinearLayout createTabContent() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BG);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(16), dp(14), dp(16), dp(28));
        scroll.addView(content, new ScrollView.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        tabContentFrame.addView(scroll, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        tabViews.add(scroll);
        return content;
    }

    private View buildBottomNavigation() {
        bottomNav = new BottomNavigationView(this);
        bottomNav.setBackgroundColor(SURFACE);
        bottomNav.inflateMenu(R.menu.bottom_nav_menu);
        bottomNav.setLabelVisibilityMode(BottomNavigationView.LABEL_VISIBILITY_LABELED);
        bottomNav.setItemActiveIndicatorColor(ColorStateList.valueOf(withAlpha(PRIMARY, 75)));
        int[][] states = new int[][] {
            new int[] {android.R.attr.state_checked},
            new int[] {}
        };
        int[] colors = new int[] {PRIMARY, MUTED};
        ColorStateList navColors = new ColorStateList(states, colors);
        bottomNav.setItemIconTintList(navColors);
        bottomNav.setItemTextColor(navColors);
        bottomNav.setOnItemSelectedListener(item -> {
            if (updatingBottomNav) return true;
            int id = item.getItemId();
            updatingBottomNav = true;
            try {
                if (id == R.id.nav_upload) selectTab(TAB_UPLOAD, false);
                else if (id == R.id.nav_queue) selectTab(TAB_QUEUE, false);
                else if (id == R.id.nav_activity) selectTab(TAB_ACTIVITY, false);
                else if (id == R.id.nav_settings) selectTab(TAB_SETTINGS, false);
            } finally {
                updatingBottomNav = false;
            }
            return true;
        });
        return bottomNav;
    }

    private void selectTab(int index) {
        selectTab(index, true);
    }

    private void selectTab(int index, boolean syncBottomNav) {
        if (index < 0 || index >= tabViews.size()) return;
        currentTab = index;
        for (int i = 0; i < tabViews.size(); i += 1) {
            tabViews.get(i).setVisibility(i == index ? View.VISIBLE : View.GONE);
        }
        if (syncBottomNav && bottomNav != null) {
            int[] menuIds = {R.id.nav_upload, R.id.nav_queue, R.id.nav_activity, R.id.nav_settings};
            if (bottomNav.getSelectedItemId() != menuIds[index]) {
                updatingBottomNav = true;
                try {
                    bottomNav.setSelectedItemId(menuIds[index]);
                } finally {
                    updatingBottomNav = false;
                }
            }
        }
        if (index == TAB_ACTIVITY) {
            loadJobs(true);
            loadQuota(false);
        }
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
        boolean dark = isDarkMode();
        boolean useDynamic = prefs.getBoolean(KEY_DYNAMIC_COLORS, false);
        if (useDynamic) {
            BG = MaterialColors.getColor(this, android.R.attr.colorBackground, dark ? Color.rgb(20, 22, 37) : Color.rgb(244, 243, 252));
            SURFACE = MaterialColors.getColor(this, com.google.android.material.R.attr.colorSurface, dark ? Color.rgb(32, 36, 58) : Color.WHITE);
            SURFACE_ALT = MaterialColors.getColor(this, com.google.android.material.R.attr.colorSurfaceContainer, dark ? Color.rgb(42, 47, 76) : Color.rgb(236, 234, 249));
            INPUT_BG = SURFACE_ALT;
            TEXT = MaterialColors.getColor(this, com.google.android.material.R.attr.colorOnSurface, dark ? Color.rgb(248, 250, 252) : Color.rgb(24, 26, 42));
            MUTED = MaterialColors.getColor(this, com.google.android.material.R.attr.colorOnSurfaceVariant, dark ? Color.rgb(180, 188, 214) : Color.rgb(75, 82, 112));
            PRIMARY = MaterialColors.getColor(this, com.google.android.material.R.attr.colorPrimary, dark ? Color.rgb(139, 123, 255) : Color.rgb(91, 75, 219));
            PRIMARY_DARK = PRIMARY;
            ON_PRIMARY = MaterialColors.getColor(this, com.google.android.material.R.attr.colorOnPrimary, Color.WHITE);
            BORDER = MaterialColors.getColor(this, com.google.android.material.R.attr.colorOutline, dark ? Color.rgb(70, 80, 122) : Color.rgb(156, 163, 199));
        } else if (dark) {
            BG = Color.rgb(20, 22, 37);
            SURFACE = Color.rgb(32, 36, 58);
            SURFACE_ALT = Color.rgb(42, 47, 76);
            INPUT_BG = SURFACE_ALT;
            TEXT = Color.rgb(248, 250, 252);
            MUTED = Color.rgb(180, 188, 214);
            PRIMARY = Color.rgb(139, 123, 255);
            PRIMARY_DARK = PRIMARY;
            ON_PRIMARY = Color.WHITE;
            BORDER = Color.rgb(70, 80, 122);
        } else {
            BG = Color.rgb(244, 243, 252);
            SURFACE = Color.WHITE;
            SURFACE_ALT = Color.rgb(236, 234, 249);
            INPUT_BG = SURFACE_ALT;
            TEXT = Color.rgb(24, 26, 42);
            MUTED = Color.rgb(75, 82, 112);
            PRIMARY = Color.rgb(91, 75, 219);
            PRIMARY_DARK = PRIMARY;
            ON_PRIMARY = Color.WHITE;
            BORDER = Color.rgb(156, 163, 199);
        }
        if (dark) {
            ACCENT_CYAN = Color.rgb(56, 189, 248);
            ACCENT_CORAL = Color.rgb(244, 114, 182);
            SUCCESS = Color.rgb(52, 211, 153);
            WARNING = Color.rgb(251, 191, 36);
            DANGER = Color.rgb(251, 113, 133);
        } else {
            ACCENT_CYAN = Color.rgb(2, 132, 199);
            ACCENT_CORAL = Color.rgb(219, 39, 119);
            SUCCESS = Color.rgb(16, 185, 129);
            WARNING = Color.rgb(217, 119, 6);
            DANGER = Color.rgb(225, 29, 72);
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
        card.addView(text("Aspetto Material 3", 17, TEXT, Typeface.BOLD));
        String mode = prefs.getString("theme_mode", "system");
        String label = "system".equals(mode) ? "Segue il sistema" : ("dark".equals(mode) ? "Tema scuro" : "Tema chiaro");
        TextView current = text("Tema attuale: " + label, 12, MUTED, Typeface.NORMAL);
        card.addView(current, matchTop(dp(4)));
        Button change = secondaryButton("Cambia tema");
        change.setOnClickListener(view -> {
            String[] themes = {"Segui il sistema", "Chiaro", "Scuro"};
            String[] values = {"system", "light", "dark"};
            int selected = "dark".equals(mode) ? 2 : ("light".equals(mode) ? 1 : 0);
            new MaterialAlertDialogBuilder(this)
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

        if (Build.VERSION.SDK_INT >= 31) {
            MaterialSwitch dynamicSwitch = new MaterialSwitch(this);
            dynamicSwitch.setText("Colori dinamici Material You");
            dynamicSwitch.setTextColor(TEXT);
            dynamicSwitch.setChecked(prefs.getBoolean(KEY_DYNAMIC_COLORS, false));
            dynamicSwitch.setOnCheckedChangeListener((btn, checked) -> {
                prefs.edit().putBoolean(KEY_DYNAMIC_COLORS, checked).apply();
                recreate();
            });
            card.addView(dynamicSwitch, matchTop(dp(10)));
        }
        return card;
    }

    private View infoCard() {
        LinearLayout card = card();
        card.addView(text("Informazioni", 17, TEXT, Typeface.BOLD));
        card.addView(text("Teo v2.2.0 · Material 3\nLe foto vengono compresse sul telefono. Il server viene contattato solo su reti fidate, VPN o emulatore locale.", 12, MUTED, Typeface.NORMAL), matchTop(dp(6)));
        return card;
    }

    private View modelSettingsCard() {
        LinearLayout card = card();
        card.addView(text("Modello Vision AI predefinito", 17, TEXT, Typeface.BOLD));
        card.addView(text("Imposta il modello predefinito usato dal server Teo quando acquisisci foto o PDF.", 12, MUTED, Typeface.NORMAL), matchTop(dp(4)));

        settingsModelDropdown = exposedDropdown();
        settingsModelAdapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, settingsModels);
        settingsModelDropdown.setAdapter(settingsModelAdapter);
        settingsModelDropdown.setOnItemClickListener((parent, view, position, id) -> {
            if (position >= 0 && position < settingsModels.size()) {
                TeoModels.AiModelItem chosen = settingsModels.get(position);
                if (!chosen.id.isEmpty()) {
                    saveDefaultVisionModel(chosen.id);
                }
            }
        });
        card.addView(dropdownContainer("Modello Vision predefinito", settingsModelDropdown), matchTop(dp(12)));

        Button refreshModels = secondaryButton("Aggiorna elenco modelli");
        refreshModels.setOnClickListener(v -> fetchModelsAndSettings(true));
        card.addView(refreshModels, matchTop(dp(10)));
        return card;
    }

    private View quotaCard() {
        LinearLayout card = card();
        LinearLayout hdr = new LinearLayout(this);
        hdr.setOrientation(LinearLayout.HORIZONTAL);
        hdr.setGravity(Gravity.CENTER_VERTICAL);
        hdr.addView(text("Quota Google AI", 17, TEXT, Typeface.BOLD), new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        refreshQuotaBtn = smallButton("Aggiorna");
        refreshQuotaBtn.setOnClickListener(v -> loadQuota(true));
        hdr.addView(refreshQuotaBtn);
        card.addView(hdr);

        quotaStatusView = text("Caricamento quota…", 12, MUTED, Typeface.NORMAL);
        card.addView(quotaStatusView, matchTop(dp(4)));
        quotaContainer = new LinearLayout(this);
        quotaContainer.setOrientation(LinearLayout.VERTICAL);
        card.addView(quotaContainer, matchTop(dp(8)));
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
        card.addView(text("Seleziona foto o PDF. Le foto vengono ottimizzate localmente; i PDF vengono divisi automaticamente in parti per ridurre token e tempi.", 12, MUTED, Typeface.NORMAL));

        LinearLayout sourceButtons = new LinearLayout(this);
        sourceButtons.setOrientation(LinearLayout.HORIZONTAL);
        sourceButtons.setPadding(0, dp(12), 0, 0);
        Button gallery = tintedButton("Foto", PRIMARY);
        gallery.setOnClickListener(view -> pickImages());
        sourceButtons.addView(gallery, weighted());
        Button pdf = tintedButton("PDF", ACCENT_CORAL);
        pdf.setOnClickListener(view -> pickPdf());
        sourceButtons.addView(pdf, weightedWithStart(dp(8)));
        Button camera = tintedButton("Scatta foto", ACCENT_CYAN);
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
        selectedCountBadge = text("0 file selezionati", 11, MUTED, Typeface.BOLD);
        reviewRow.addView(selectedCountBadge, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button reviewImages = smallButton("Rivedi ordine");
        reviewImages.setOnClickListener(view -> showReviewImagesDialog());
        reviewRow.addView(reviewImages);
        card.addView(reviewRow);
        renderSelectedFiles();

        LinearLayout courseField = new LinearLayout(this);
        courseField.setOrientation(LinearLayout.VERTICAL);
        courseDropdown = exposedDropdown();
        courseAdapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, courses);
        courseDropdown.setAdapter(courseAdapter);
        courseDropdown.setOnItemClickListener((parent, view, position, id) -> {
            setCourseSelection(position);
        });
        courseField.addView(dropdownContainer("Corso", courseDropdown));

        LinearLayout courseActions = new LinearLayout(this);
        courseActions.setOrientation(LinearLayout.HORIZONTAL);
        courseActions.setGravity(Gravity.END);
        Button addCourse = smallButton("+ Nuovo corso");
        addCourse.setOnClickListener(view -> showCreateCourseDialog());
        courseActions.addView(addCourse);
        Button manageCourses = smallButton("Gestisci corsi");
        LinearLayout.LayoutParams manageCourseParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        manageCourseParams.setMarginStart(dp(8));
        manageCourses.setOnClickListener(view -> showManageCoursesDialog());
        courseActions.addView(manageCourses, manageCourseParams);
        courseField.addView(courseActions, matchTop(dp(6)));
        card.addView(courseField, matchTop(dp(12)));

        lessonDropdown = exposedDropdown();
        lessons.add(TeoModels.LessonItem.automaticNew());
        lessonAdapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, lessons);
        lessonDropdown.setAdapter(lessonAdapter);
        lessonDropdown.setText(lessons.get(0).displayLabel(), false);
        lessonDropdown.setOnItemClickListener((parent, view, position, id) -> {
            selectedLessonPos = position;
        });
        card.addView(dropdownContainer("Lezione specifica", lessonDropdown), matchTop(dp(10)));

        uploadModelDropdown = exposedDropdown();
        uploadModelAdapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, uploadModels);
        uploadModelDropdown.setAdapter(uploadModelAdapter);
        uploadModelDropdown.setOnItemClickListener((parent, view, position, id) -> {
            if (position >= 0 && position < uploadModels.size()) {
                selectedUploadModelId = uploadModels.get(position).id;
                prefs.edit().putString(KEY_UPLOAD_MODEL_OVERRIDE, selectedUploadModelId).apply();
            }
        });
        card.addView(dropdownContainer("Modello AI per questo caricamento", uploadModelDropdown), matchTop(dp(10)));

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

        uploadProgress = linearProgress();
        card.addView(uploadProgress, matchTop(dp(12)));

        uploadButton = primaryButton("Metti in coda");
        uploadButton.setOnClickListener(view -> uploadNotes());
        card.addView(uploadButton, matchTop(dp(10)));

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
        if (selectedCountBadge != null) {
            selectedCountBadge.setText(selectedFiles.size() + (selectedFiles.size() == 1 ? " file selezionato" : " file selezionati"));
        }
        selectedContainer.removeAllViews();
        if (selectedFiles.isEmpty()) {
            TextView empty = text("Nessun file selezionato.", 12, MUTED, Typeface.NORMAL);
            empty.setPadding(dp(2), dp(8), dp(2), dp(8));
            selectedContainer.addView(empty);
            return;
        }

        for (int index = 0; index < selectedFiles.size(); index++) {
            UploadPart part = selectedFiles.get(index);
            final int pos = index;
            MaterialCardView cardWrap = new MaterialCardView(this);
            cardWrap.setRadius(dp(14));
            cardWrap.setStrokeWidth(dp(1));
            cardWrap.setStrokeColor(BORDER);
            cardWrap.setCardBackgroundColor(SURFACE_ALT);
            cardWrap.setCardElevation(0);
            LinearLayout.LayoutParams wrapParams = new LinearLayout.LayoutParams(dp(100), ViewGroup.LayoutParams.WRAP_CONTENT);
            if (index > 0) wrapParams.setMarginStart(dp(8));
            cardWrap.setLayoutParams(wrapParams);

            LinearLayout col = new LinearLayout(this);
            col.setOrientation(LinearLayout.VERTICAL);

            FrameLayout frame = new FrameLayout(this);
            if (isPdf(part)) {
                TextView pdf = text("PDF", 13, DANGER, Typeface.BOLD);
                pdf.setGravity(Gravity.CENTER);
                pdf.setBackgroundColor(SURFACE_ALT);
                pdf.setContentDescription("PDF " + (index + 1));
                pdf.setOnClickListener(view -> showReviewImagesDialog());
                frame.addView(pdf, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(88)));
            } else {
                ImageView image = new ImageView(this);
                image.setScaleType(ImageView.ScaleType.CENTER_CROP);
                image.setBackgroundColor(SURFACE_ALT);
                image.setContentDescription("Anteprima " + (index + 1));
                image.setOnClickListener(view -> showReviewImagesDialog());
                ThumbnailLoader.load(this, part.uri, dp(100), image);
                frame.addView(image, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(88)));
            }

            TextView idxBadge = badge(String.valueOf(index + 1), ON_PRIMARY, withAlpha(PRIMARY, 220));
            FrameLayout.LayoutParams idxParams = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP | Gravity.START);
            idxParams.setMargins(dp(4), dp(4), 0, 0);
            frame.addView(idxBadge, idxParams);

            TextView remove = text("×", 16, ON_PRIMARY, Typeface.BOLD);
            remove.setGravity(Gravity.CENTER);
            GradientDrawable removeBg = new GradientDrawable();
            removeBg.setColor(Color.argb(200, 20, 16, 45));
            removeBg.setCornerRadius(dp(12));
            remove.setBackground(removeBg);
            FrameLayout.LayoutParams removeParams = new FrameLayout.LayoutParams(dp(24), dp(24), Gravity.TOP | Gravity.END);
            removeParams.setMargins(0, dp(4), dp(4), 0);
            remove.setContentDescription("Rimuovi file " + (index + 1));
            remove.setOnClickListener(view -> {
                selectedFiles.remove(pos);
                renderSelectedFiles();
            });
            frame.addView(remove, removeParams);
            col.addView(frame);

            LinearLayout moveRow = new LinearLayout(this);
            moveRow.setOrientation(LinearLayout.HORIZONTAL);
            moveRow.setGravity(Gravity.CENTER);
            moveRow.setPadding(dp(2), dp(2), dp(2), dp(2));
            TextView leftBtn = text("◀", 12, index > 0 ? PRIMARY : MUTED, Typeface.BOLD);
            leftBtn.setGravity(Gravity.CENTER);
            leftBtn.setPadding(dp(8), dp(4), dp(8), dp(4));
            leftBtn.setEnabled(index > 0);
            leftBtn.setOnClickListener(v -> {
                if (pos > 0) {
                    Collections.swap(selectedFiles, pos, pos - 1);
                    renderSelectedFiles();
                }
            });
            TextView rightBtn = text("▶", 12, index < selectedFiles.size() - 1 ? PRIMARY : MUTED, Typeface.BOLD);
            rightBtn.setGravity(Gravity.CENTER);
            rightBtn.setPadding(dp(8), dp(4), dp(8), dp(4));
            rightBtn.setEnabled(index < selectedFiles.size() - 1);
            rightBtn.setOnClickListener(v -> {
                if (pos < selectedFiles.size() - 1) {
                    Collections.swap(selectedFiles, pos, pos + 1);
                    renderSelectedFiles();
                }
            });
            moveRow.addView(leftBtn, weighted());
            moveRow.addView(rightBtn, weighted());
            col.addView(moveRow);

            cardWrap.addView(col);
            selectedContainer.addView(cardWrap);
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
        if (index > 0) {
            setCourseSelection(index);
        } else {
            setCourseSelection(0);
        }
    }

    private void setCourseSelection(int position) {
        if (position < 0 || position >= courses.size()) position = 0;
        selectedCoursePos = position;
        TeoModels.CourseItem selected = courses.get(position);
        if (courseDropdown != null) {
            courseDropdown.setText(selected.name, false);
        }
        String selectedId = selected.isPlaceholder() ? "" : selected.id;
        String selectedName = selected.isPlaceholder() ? "" : selected.name;
        prefs.edit()
            .putString(KEY_SELECTED_COURSE_ID, selectedId)
            .putString(KEY_SELECTED_COURSE_NAME, selectedName)
            .apply();
        onCourseChanged(selected.isPlaceholder() ? null : selected);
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
        if (selectedCoursePos < 0 || selectedCoursePos >= courses.size()) return null;
        TeoModels.CourseItem item = courses.get(selectedCoursePos);
        return item.isPlaceholder() ? null : item;
    }

    private TeoModels.LessonItem getSelectedLessonItem() {
        if (selectedLessonPos < 0 || selectedLessonPos >= lessons.size()) return null;
        TeoModels.LessonItem item = lessons.get(selectedLessonPos);
        return item.isAutomaticNew() ? null : item;
    }

    private void setLessonSelection(int position) {
        if (position < 0 || position >= lessons.size()) position = 0;
        selectedLessonPos = position;
        if (lessonDropdown != null && !lessons.isEmpty()) {
            lessonDropdown.setText(lessons.get(position).displayLabel(), false);
        }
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
        setLessonSelection(0);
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
                        if (!previouslySelectedLessonId.isEmpty()) {
                            for (int i = 0; i < lessons.size(); i += 1) {
                                if (previouslySelectedLessonId.equals(lessons.get(i).id)) {
                                    setLessonSelection(i);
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
            setCourseSelection(existing);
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
        setCourseSelection(idx);
        toast(message);
    }

    private void showCreateCourseDialog() {
        EditText input = editText("Es. Meccanica del volo", InputType.TYPE_CLASS_TEXT);
        input.setPadding(dp(14), dp(10), dp(14), dp(10));
        new MaterialAlertDialogBuilder(this)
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
        if (index > 0) {
            if (selectedCoursePos != index) {
                setCourseSelection(index);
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
        boolean trusted = TrustedNetworkManager.isOnVpn(this) || TrustedNetworkManager.isCurrentNetworkTrusted(this);
        boolean compat = TrustedNetworkManager.isCompatibilityMode(this);
        if (topNetworkChip != null) {
            if (compat) {
                topNetworkChip.setText("Compatibilità rete");
                topNetworkChip.setTextColor(WARNING);
                topNetworkChip.setChipBackgroundColor(ColorStateList.valueOf(withAlpha(WARNING, 38)));
                topNetworkChip.setChipStrokeColor(ColorStateList.valueOf(withAlpha(WARNING, 130)));
            } else {
                int chipColor = trusted ? SUCCESS : WARNING;
                topNetworkChip.setText(trusted ? "● Rete sicura" : "Rete non autorizzata");
                topNetworkChip.setTextColor(chipColor);
                topNetworkChip.setChipBackgroundColor(ColorStateList.valueOf(withAlpha(chipColor, 38)));
                topNetworkChip.setChipStrokeColor(ColorStateList.valueOf(withAlpha(chipColor, 130)));
            }
        }
        if (topStatusView != null) {
            topStatusView.setText(api != null ? api.getBaseUrl() : "");
            topStatusView.setTextColor(MUTED);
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
        new MaterialAlertDialogBuilder(this)
            .setTitle("Reti fidate")
            .setItems(items, (dialog, which) -> new MaterialAlertDialogBuilder(this)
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

        queueStatusView = text("Nessun caricamento in sospeso.", 13, MUTED, Typeface.NORMAL);
        queuePanel.addView(queueStatusView, matchTop(dp(10)));
        queueProgress = linearProgress();
        queuePanel.addView(queueProgress, matchTop(dp(8)));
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
        if (bottomNav != null) {
            BadgeDrawable badge = bottomNav.getOrCreateBadge(R.id.nav_queue);
            int total = pending + failed;
            badge.setVisible(total > 0);
            badge.setNumber(total);
        }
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

        AlertDialog dialog = new MaterialAlertDialogBuilder(this)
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
        new MaterialAlertDialogBuilder(this)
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

        new MaterialAlertDialogBuilder(this)
            .setTitle(course.name)
            .setItems(actions, (dialog, which) -> {
                String action = actions[which];
                if ("Seleziona".equals(action)) {
                    int index = findCourseIndex(course.id, course.name);
                    if (index > 0) setCourseSelection(index);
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
        new MaterialAlertDialogBuilder(this)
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
                if (newIndex > 0) setCourseSelection(newIndex);
                toast("Corso rinominato.");
            })
            .show();
    }

    private void deleteCourse(TeoModels.CourseItem course) {
        new MaterialAlertDialogBuilder(this)
            .setTitle("Rimuovere il corso dall'elenco?")
            .setMessage(course.name + "\n\nLe lezioni e le note sul server Teo non verranno eliminate.")
            .setNegativeButton("Annulla", null)
            .setPositiveButton("Rimuovi", (dialog, which) -> {
                int index = findCourseIndex(course.id, course.name);
                if (index > 0) courses.remove(index);
                if (course.name.equals(prefs.getString(KEY_SELECTED_COURSE_NAME, ""))
                    || (!course.id.isEmpty() && course.id.equals(prefs.getString(KEY_SELECTED_COURSE_ID, "")))) {
                    setCourseSelection(0);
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
                        fetchModelsAndSettings(false);
                        loadQuota(false);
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
                item.model = selectedUploadModelId;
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
                    setLessonSelection(0);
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
        runAsync(() -> {
            try {
                ApiResponse response = api.get("/api/jobs?limit=30");
                if (response.code == 401) {
                    runOnUiIfAlive(() -> {
                        authenticated = false;
                        loginCard.setVisibility(View.VISIBLE);
                    });
                    return;
                }
                if (!response.isOk()) throw new IOException(response.errorMessage());
                List<TeoModels.JobSummary> jobs = TeoJsonParser.parseJobsListResponse(response.body);
                runOnUiIfAlive(() -> renderJobs(jobs));
            } catch (Exception error) {
                if (!silent) runOnUiIfAlive(() -> toast(safeMessage(error)));
                runOnUiIfAlive(() -> historyStatus.setText("Storico non disponibile: " + safeMessage(error)));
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
        runAsync(() -> {
            try {
                ApiResponse response = api.get("/api/jobs/" + jobId);
                if (response.code == 401) {
                    runOnUiIfAlive(() -> {
                        authenticated = false;
                        loginCard.setVisibility(View.VISIBLE);
                    });
                    return;
                }
                if (!response.isOk()) throw new IOException(response.errorMessage());
                TeoModels.JobDetail job = TeoJsonParser.parseJobDetailResponse(response.body);
                if (job == null) throw new IOException("Risposta dettaglio job non valida.");
                runOnUiIfAlive(() -> showJobDialog(job));
            } catch (Exception error) {
                runOnUiIfAlive(() -> toast(safeMessage(error)));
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

        MaterialAlertDialogBuilder builder = new MaterialAlertDialogBuilder(this)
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
        new MaterialAlertDialogBuilder(this)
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

    private LinearProgressIndicator linearProgress() {
        LinearProgressIndicator indicator = new LinearProgressIndicator(this);
        indicator.setIndeterminate(true);
        indicator.setVisibility(View.GONE);
        indicator.setTrackCornerRadius(dp(4));
        return indicator;
    }

    private MaterialAutoCompleteTextView exposedDropdown() {
        MaterialAutoCompleteTextView dropdown = new MaterialAutoCompleteTextView(this);
        dropdown.setInputType(InputType.TYPE_NULL);
        dropdown.setKeyListener(null);
        dropdown.setTextColor(TEXT);
        dropdown.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        dropdown.setPadding(dp(12), dp(12), dp(12), dp(12));
        return dropdown;
    }

    private TextInputLayout dropdownContainer(String hint, MaterialAutoCompleteTextView dropdown) {
        TextInputLayout til = new TextInputLayout(this, null, com.google.android.material.R.attr.textInputOutlinedExposedDropdownMenuStyle);
        til.setHint(hint);
        til.setBoxBackgroundMode(TextInputLayout.BOX_BACKGROUND_OUTLINE);
        til.setBoxBackgroundColor(INPUT_BG);
        til.setBoxStrokeColor(PRIMARY);
        til.setDefaultHintTextColor(ColorStateList.valueOf(MUTED));
        til.setBoxCornerRadii(dp(12), dp(12), dp(12), dp(12));
        til.setEndIconMode(TextInputLayout.END_ICON_DROPDOWN_MENU);
        til.setEndIconTintList(ColorStateList.valueOf(ACCENT_CYAN));
        til.addView(dropdown, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return til;
    }

    private View field(String label, EditText input) {
        String placeholder = "";
        if (input.getHint() != null) {
            placeholder = input.getHint().toString();
            input.setHint(null);
        }
        if (input instanceof TextInputEditText && input.getParent() instanceof TextInputLayout) {
            TextInputLayout parentTil = (TextInputLayout) input.getParent();
            parentTil.setHint(label);
            if (!placeholder.isEmpty()) parentTil.setPlaceholderText(placeholder);
            return parentTil;
        }
        TextInputLayout til = new TextInputLayout(this);
        til.setHint(label);
        if (!placeholder.isEmpty()) til.setPlaceholderText(placeholder);
        til.setBoxBackgroundMode(TextInputLayout.BOX_BACKGROUND_OUTLINE);
        til.setBoxBackgroundColor(INPUT_BG);
        til.setBoxStrokeColor(PRIMARY);
        til.setDefaultHintTextColor(ColorStateList.valueOf(MUTED));
        til.setBoxCornerRadii(dp(12), dp(12), dp(12), dp(12));
        til.addView(input, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return til;
    }

    private EditText editText(String hint, int inputType) {
        TextInputEditText input = new TextInputEditText(this);
        input.setHint(hint);
        input.setTextColor(TEXT);
        input.setHintTextColor(MUTED);
        input.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        input.setInputType(inputType);
        input.setSingleLine(!((inputType & InputType.TYPE_TEXT_FLAG_MULTI_LINE) != 0));
        input.setPadding(dp(12), dp(12), dp(12), dp(12));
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
        MaterialButton button = new MaterialButton(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextColor(ON_PRIMARY);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        button.setBackgroundTintList(ColorStateList.valueOf(PRIMARY));
        button.setCornerRadius(dp(14));
        button.setMinHeight(dp(48));
        return button;
    }

    private Button secondaryButton(String label) {
        return tintedButton(label, PRIMARY);
    }

    private Button tintedButton(String label, int accentColor) {
        MaterialButton button = new MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextColor(isDarkMode() ? TEXT : accentColor);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        button.setStrokeColor(ColorStateList.valueOf(withAlpha(accentColor, 145)));
        button.setStrokeWidth(dp(1));
        button.setBackgroundTintList(ColorStateList.valueOf(withAlpha(accentColor, 46)));
        button.setCornerRadius(dp(14));
        button.setMinHeight(dp(46));
        return button;
    }

    private Button smallButton(String label) {
        MaterialButton button = (MaterialButton) secondaryButton(label);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        button.setMinHeight(dp(38));
        button.setPadding(dp(12), dp(4), dp(12), dp(4));
        return button;
    }

    private void loadCachedModels() {
        List<TeoModels.AiModelItem> cached = TeoJsonParser.deserializeModels(prefs.getString(KEY_MODELS_CACHE, "[]"));
        serverDefaultVisionModel = prefs.getString(KEY_SERVER_VISION_MODEL, "");
        selectedUploadModelId = prefs.getString(KEY_UPLOAD_MODEL_OVERRIDE, "");
        refreshModelDropdowns(cached);
    }

    private void refreshModelDropdowns(List<TeoModels.AiModelItem> fetched) {
        List<TeoModels.AiModelItem> base = fetched == null ? Collections.emptyList() : fetched;
        String defLabel = serverDefaultVisionModel;
        for (TeoModels.AiModelItem m : base) {
            if (m.id.equals(serverDefaultVisionModel)) {
                defLabel = m.label;
                break;
            }
        }
        uploadModels.clear();
        uploadModels.add(TeoModels.AiModelItem.serverDefault(defLabel));
        uploadModels.addAll(base);
        if (uploadModelAdapter != null) uploadModelAdapter.notifyDataSetChanged();
        if (uploadModelDropdown != null) {
            TeoModels.AiModelItem selectedItem = uploadModels.get(0);
            for (TeoModels.AiModelItem m : uploadModels) {
                if (m.id.equals(selectedUploadModelId)) {
                    selectedItem = m;
                    break;
                }
            }
            selectedUploadModelId = selectedItem.id;
            uploadModelDropdown.setText(selectedItem.label, false);
        }

        settingsModels.clear();
        settingsModels.addAll(base);
        if (settingsModelAdapter != null) settingsModelAdapter.notifyDataSetChanged();
        if (settingsModelDropdown != null && !settingsModels.isEmpty()) {
            TeoModels.AiModelItem chosen = settingsModels.get(0);
            for (TeoModels.AiModelItem m : settingsModels) {
                if (m.id.equals(serverDefaultVisionModel)) {
                    chosen = m;
                    break;
                }
            }
            settingsModelDropdown.setText(chosen.label, false);
        }
    }

    private void fetchModelsAndSettings(boolean showToast) {
        if (!serverNetworkAllowed(false)) return;
        executor.execute(() -> {
            try {
                ApiResponse modelsResp = api.get("/api/models");
                ApiResponse settingsResp = api.get("/api/settings");
                List<TeoModels.AiModelItem> fetched = modelsResp.isOk()
                    ? TeoJsonParser.parseModelsResponse(modelsResp.body)
                    : Collections.emptyList();
                String visionModel = settingsResp.isOk()
                    ? TeoJsonParser.parseVisionModelSetting(settingsResp.body)
                    : "";
                if (!fetched.isEmpty()) {
                    prefs.edit().putString(KEY_MODELS_CACHE, TeoJsonParser.serializeModels(fetched)).apply();
                }
                if (!visionModel.isEmpty()) {
                    prefs.edit().putString(KEY_SERVER_VISION_MODEL, visionModel).apply();
                }
                runOnUiThread(() -> {
                    if (!visionModel.isEmpty()) serverDefaultVisionModel = visionModel;
                    refreshModelDropdowns(fetched.isEmpty()
                        ? TeoJsonParser.deserializeModels(prefs.getString(KEY_MODELS_CACHE, "[]"))
                        : fetched);
                    if (showToast) toast("Elenco modelli aggiornato.");
                });
            } catch (Exception error) {
                if (showToast) runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private void saveDefaultVisionModel(String modelId) {
        if (!serverNetworkAllowed(true)) return;
        executor.execute(() -> {
            try {
                ApiResponse resp = api.putJson("/api/settings", TeoJsonParser.buildVisionModelSettingPayload(modelId));
                if (!resp.isOk()) throw new IOException(resp.errorMessage());
                prefs.edit().putString(KEY_SERVER_VISION_MODEL, modelId).apply();
                runOnUiThread(() -> {
                    serverDefaultVisionModel = modelId;
                    refreshModelDropdowns(TeoJsonParser.deserializeModels(prefs.getString(KEY_MODELS_CACHE, "[]")));
                    toast("Modello Vision predefinito salvato su Teo.");
                });
            } catch (Exception error) {
                runOnUiThread(() -> toast(safeMessage(error)));
            }
        });
    }

    private void loadQuota(boolean forceRefresh) {
        if (quotaStatusView == null || !serverNetworkAllowed(forceRefresh)) return;
        if (forceRefresh) {
            quotaStatusView.setText("Aggiornamento quota in corso…");
            if (refreshQuotaBtn != null) refreshQuotaBtn.setEnabled(false);
        }
        runAsync(() -> {
            try {
                ApiResponse resp = forceRefresh
                    ? api.postJson("/api/quota/refresh", "{}")
                    : api.get("/api/quota");
                if (!resp.isOk()) {
                    String err = resp.errorMessage();
                    runOnUiIfAlive(() -> {
                        if (refreshQuotaBtn != null) refreshQuotaBtn.setEnabled(true);
                        quotaStatusView.setText("Errore quota: " + err);
                    });
                    return;
                }
                TeoModels.QuotaSummary summary = TeoJsonParser.parseQuotaResponse(resp.body);
                runOnUiIfAlive(() -> {
                    if (refreshQuotaBtn != null) refreshQuotaBtn.setEnabled(true);
                    renderQuota(summary);
                });
            } catch (Exception error) {
                String msg = safeMessage(error);
                runOnUiIfAlive(() -> {
                    if (refreshQuotaBtn != null) refreshQuotaBtn.setEnabled(true);
                    quotaStatusView.setText("Errore rete quota: " + msg);
                });
            }
        });
    }

    private void renderQuota(TeoModels.QuotaSummary summary) {
        if (quotaStatusView == null || quotaContainer == null) return;
        quotaContainer.removeAllViews();
        if (summary == null || !summary.available || summary.pools.isEmpty()) {
            quotaStatusView.setText(summary != null && !summary.error.isEmpty()
                ? summary.error
                : "Quota non ancora disponibile sul server.");
            return;
        }
        String tier = summary.planTier.isEmpty() ? "Google AI" : summary.planTier;
        quotaStatusView.setText("Piano attivo: " + tier);
        for (TeoModels.QuotaPoolItem pool : summary.pools) {
            quotaContainer.addView(text(pool.label, 13, ACCENT_CYAN, Typeface.BOLD), matchTop(dp(6)));
            for (TeoModels.QuotaWindowItem win : pool.windows) {
                int barColor = win.remainingPct > 50f ? SUCCESS : (win.remainingPct >= 20f ? WARNING : DANGER);
                LinearLayout row = new LinearLayout(this);
                row.setOrientation(LinearLayout.VERTICAL);
                LinearLayout lblRow = new LinearLayout(this);
                lblRow.setOrientation(LinearLayout.HORIZONTAL);
                lblRow.addView(text(win.label, 11, MUTED, Typeface.NORMAL), new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
                lblRow.addView(text(String.format(Locale.ITALY, "%.0f%%", win.remainingPct), 11, barColor, Typeface.BOLD));
                row.addView(lblRow);

                LinearProgressIndicator bar = new LinearProgressIndicator(this);
                bar.setIndeterminate(false);
                bar.setMax(100);
                bar.setProgress(Math.round(win.remainingPct));
                bar.setIndicatorColor(barColor);
                bar.setTrackColor(withAlpha(BORDER, 140));
                bar.setTrackCornerRadius(dp(4));
                row.addView(bar, matchTop(dp(3)));
                quotaContainer.addView(row, matchTop(dp(4)));
            }
        }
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

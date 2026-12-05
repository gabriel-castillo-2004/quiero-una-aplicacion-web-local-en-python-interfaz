const csrfMeta = document.querySelector('meta[name="csrf-token"]');
const csrfToken = csrfMeta ? csrfMeta.getAttribute('content') : '';
const form = document.getElementById('download-form');
const urlInput = document.getElementById('url-input');
const pasteBtn = document.getElementById('paste-btn');
const destInput = document.getElementById('dest-input');
const pickFolderBtn = document.getElementById('pick-folder-btn');
const recentDirsChips = document.getElementById('recent-dirs-chips');
const formatQualitySelect = document.getElementById('format-quality-select');
const concurrencySelect = document.getElementById('concurrency-select');
const skipDuplicatesCheckbox = document.getElementById('skip-duplicates-checkbox');
const normalizeCheckbox = document.getElementById('normalize-audio-checkbox');
const braveCookiesCheckbox = document.getElementById('brave-cookies-checkbox');
const localCookiesCheckbox = document.getElementById('local-cookies-checkbox');
const cookiesFileInput = document.getElementById('cookies-file-input');
const submitBtn = document.getElementById('submit-btn');
const cancelBtn = document.getElementById('cancel-btn');
const openFolderBtn = document.getElementById('open-folder-btn');
const downloadedCountEl = document.getElementById('downloaded-count');
const engineHealthPill = document.getElementById('engine-health-pill');
const engineHealthLabel = document.getElementById('engine-health-label');
const engineHealthMetrics = document.getElementById('engine-health-metrics');
const backendStatusEl = document.getElementById('backend-status');
const backendStatusText = document.getElementById('backend-status-text');
const formError = document.getElementById('form-error');
const ffmpegBanner = document.getElementById('ffmpeg-warning');
const ffmpegWarningText = document.getElementById('ffmpeg-warning-text');
const healthRemediationSteps = document.getElementById('health-remediation-steps');

const previewCard = document.getElementById('preview-card');
const previewLoading = document.getElementById('preview-loading');
const previewThumb = document.getElementById('preview-thumb');
const previewType = document.getElementById('preview-type');
const previewCount = document.getElementById('preview-count');
const previewAlreadyDownloaded = document.getElementById('preview-already-downloaded');
const previewRefreshBtn = document.getElementById('preview-refresh-btn');
const previewTitle = document.getElementById('preview-title');
const previewAuthor = document.getElementById('preview-author');
const trackSelectorDetails = document.getElementById('track-selector-details');
const previewTracksList = document.getElementById('preview-tracks-list');
const selectAllTracksBtn = document.getElementById('select-all-tracks-btn');
const selectNoneTracksBtn = document.getElementById('select-none-tracks-btn');
const selectedTracksSummary = document.getElementById('selected-tracks-summary');
const multiPreviewList = document.getElementById('multi-preview-list');

const progressCard = document.getElementById('progress-card');
const trackThumb = document.getElementById('track-thumb');
const trackTitle = document.getElementById('track-title');
const jobStatus = document.getElementById('job-status');
const trackLatencyBadge = document.getElementById('track-latency-badge');
const processingEngineEl = document.getElementById('processing-engine');
const progressBar = document.getElementById('progress-bar');
const progressPercent = document.getElementById('progress-percent');
const progressMsg = document.getElementById('progress-message');
const workerActivityLine = document.getElementById('worker-activity-line');
const queuedPlaylistsList = document.getElementById('queued-playlists-list');
const liveQueueToolbar = document.getElementById('live-queue-toolbar');
const liveQueueFilters = document.getElementById('live-queue-filters');
const pauseQueueBtn = document.getElementById('pause-queue-btn');
const retryFailedTracksBtn = document.getElementById('retry-failed-tracks-btn');
const activeWorkersCards = document.getElementById('active-workers-cards');
const liveTrackQueue = document.getElementById('live-track-queue');
const summaryEl = document.getElementById('summary');
const retryBtn = document.getElementById('retry-btn');
const downloadZipBtn = document.getElementById('download-zip-btn');

const historySearch = document.getElementById('history-search');
const historyPlaylistFilter = document.getElementById('history-playlist-filter');
const historyList = document.getElementById('history-list');
const showMoreHistoryBtn = document.getElementById('show-more-history-btn');
const clearFailedHistoryBtn = document.getElementById('clear-failed-history-btn');

const tabDownloader = document.getElementById('tab-downloader');
const activeDownloadsBadge = document.getElementById('active-downloads-badge');
const tabLibrary = document.getElementById('tab-library');
const tabTelemetry = document.getElementById('tab-telemetry');
const downloaderWorkspace = document.getElementById('downloader-workspace');
const downloaderPanel = document.getElementById('downloader-panel');
const historyCard = document.getElementById('history-card');
const telemetryCard = document.getElementById('telemetry-card');
const libraryQueueSection = document.getElementById('library-queue-section');
const libraryQueueSummary = document.getElementById('library-queue-summary');
const libraryQueueToggleBtn = document.getElementById('library-queue-toggle-btn');
const libraryQueueList = document.getElementById('library-queue-list');
const copyTelemetryReportBtn = document.getElementById('copy-telemetry-report-btn');
const telemetryRefreshBtn = document.getElementById('telemetry-refresh-btn');
const telemetryWorkersSelect = document.getElementById('telemetry-workers-select');
const kpiAvgTrack = document.getElementById('kpi-avg-track');
const kpiBreakdown = document.getElementById('kpi-breakdown');
const kpiTpm = document.getElementById('kpi-tpm');
const kpiSuccessRate = document.getElementById('kpi-success-rate');
const kpiQuarantine = document.getElementById('kpi-quarantine');
const retryQuarantineBtn = document.getElementById('retry-quarantine-btn');
const kpiCircuitBreaker = document.getElementById('kpi-circuit-breaker');
const failureCausesBody = document.getElementById('failure-causes-body');
const failedTracksBody = document.getElementById('failed-tracks-body');
const copyAllErrorsBtn = document.getElementById('copy-all-errors-btn');
const diagYtdlpVersion = document.getElementById('diag-ytdlp-version');
const diagFfmpegStatus = document.getElementById('diag-ffmpeg-status');
const diagDiskFree = document.getElementById('diag-disk-free');
const workerLiveLog = document.getElementById('worker-live-log');
const liveLogFilters = document.getElementById('live-log-filters');
const copyLiveLogBtn = document.getElementById('copy-live-log-btn');
let activeLogFilter = 'all';
let lastFailedTracks = [];
let lastLiveLogs = [];

let historyDisplayLimit = 20;
let queuedPlaylistsState = [];
let activeQueueFilter = 'active';
let isQueuePaused = false;
const LEGACY_QUEUE_FILTER_LABELS = {
  all: 'Todas',
  active: 'Activas',
  queued: 'En cola',
  completed: 'Completadas',
  failed: 'Errores',
};
const libraryCard = document.getElementById('library-card');
const libraryCountBadge = document.getElementById('library-count-badge');
const libraryDirLabel = document.getElementById('library-dir-label');
const libraryRefreshBtn = document.getElementById('library-refresh-btn');
const librarySyncAllBtn = document.getElementById('library-sync-all-btn');
const libraryPlaylistsGrid = document.getElementById('library-playlists-grid');
const librarySearch = document.getElementById('library-search');
const libraryFormatFilter = document.getElementById('library-format-filter');
const libraryList = document.getElementById('library-list');

const playerThumb = document.getElementById('player-thumb');
const playerTitle = document.getElementById('player-title');
const playerArtist = document.getElementById('player-artist');
const playerPrevBtn = document.getElementById('player-prev-btn');
const playerPlayBtn = document.getElementById('player-play-btn');
const playerNextBtn = document.getElementById('player-next-btn');
const playerSeek = document.getElementById('player-seek');
const playerTime = document.getElementById('player-time');

const globalAudio =
  document.getElementById('global-audio-player') || document.createElement('audio');
globalAudio.preload = 'metadata';

const HISTORY_STORAGE_KEY = 'yt_music_dl_history_v2';
const RECENT_DIRS_KEY = 'yt_music_dl_recent_dirs_v1';
const DEFAULT_COVER_DATA_URI =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">' +
      '<rect width="64" height="64" rx="10" fill="#121620"/>' +
      '<path d="M27 42V20l18-3v20" fill="none" stroke="#8b5cf6" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>' +
      '<circle cx="23" cy="43" r="4.5" fill="none" stroke="#06b6d4" stroke-width="3"/>' +
      '<circle cx="41" cy="39" r="4.5" fill="none" stroke="#06b6d4" stroke-width="3"/>' +
      '</svg>'
  );

function attachCoverErrorHandler(img) {
  if (!img) return;
  const applyDefaultCover = () => {
    if (img.dataset.defaultCoverApplied === '1') return;
    img.dataset.defaultCoverApplied = '1';
    img.classList.add('is-default-cover');
    img.src = DEFAULT_COVER_DATA_URI;
  };
  img.addEventListener('error', applyDefaultCover);
  if (!img.getAttribute('src')) {
    applyDefaultCover();
  } else if (img.complete && img.naturalWidth === 0) {
    applyDefaultCover();
  }
}

function setImageSource(img, url) {
  if (!img) return;
  if (url) {
    img.dataset.defaultCoverApplied = '';
    img.classList.remove('is-default-cover');
    img.src = url;
  } else {
    img.dataset.defaultCoverApplied = '1';
    img.classList.add('is-default-cover');
    img.src = DEFAULT_COVER_DATA_URI;
  }
}

attachCoverErrorHandler(previewThumb);
attachCoverErrorHandler(trackThumb);
attachCoverErrorHandler(playerThumb);

let currentJobId = null;
let lastFinishedJobId = null;
let currentJobMeta = null;
let currentPreview = null;
const multiPreviewMap = new Map();
let libraryPlaylists = [];
let ffmpegAvailable = true;
let ytdlpAvailable = true;
let downloadDirWritable = true;
let healthDetails = {};
let lastHealthData = {};
let eventSource = null;
let pollTimer = null;
let previewTimer = null;
let previewAbortController = null;
let healthTimer = null;
let pollErrorCount = 0;

function setBackendStatus(state, label) {
  if (backendStatusEl) {
    backendStatusEl.className = `status-pill is-${state}`;
    backendStatusEl.setAttribute('aria-label', `Estado de conexión con el servidor local: ${label}`);
  }
  if (backendStatusText) {
    backendStatusText.textContent = label;
  }
}

function clearFormError() {
  if (!formError) return;
  formError.replaceChildren();
  formError.classList.remove('has-error');
}

function showFormError(message, options = {}) {
  if (!formError) return;
  const { onRetry } = options;
  formError.replaceChildren();
  if (!message) {
    formError.classList.remove('has-error');
    return;
  }
  formError.classList.add('has-error');
  const textSpan = document.createElement('span');
  textSpan.className = 'error-msg-text';
  textSpan.textContent = message;
  formError.appendChild(textSpan);

  const actionsDiv = document.createElement('div');
  actionsDiv.className = 'error-msg-actions';

  if (typeof onRetry === 'function') {
    const retryBtn = document.createElement('button');
    retryBtn.type = 'button';
    retryBtn.className = 'btn-secondary btn-xs';
    retryBtn.textContent = 'Reintentar';
    retryBtn.addEventListener('click', () => {
      clearFormError();
      onRetry();
    });
    actionsDiv.appendChild(retryBtn);
  }

  const dismissBtn = document.createElement('button');
  dismissBtn.type = 'button';
  dismissBtn.className = 'btn-secondary btn-xs';
  dismissBtn.textContent = 'Cerrar';
  dismissBtn.setAttribute('aria-label', 'Cerrar mensaje de error');
  dismissBtn.addEventListener('click', clearFormError);
  actionsDiv.appendChild(dismissBtn);

  formError.appendChild(actionsDiv);
}

if (typeof window !== 'undefined' && typeof window.fetch === 'function') {
  const _nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init = undefined) => {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    if (url.startsWith('/api/health') && !url.startsWith('/api/health/diagnostics')) {
      const headers = new Headers((init && init.headers) || {});
      if (!headers.has('X-Soft-Health')) {
        headers.set('X-Soft-Health', '1');
      }
      return _nativeFetch(input, { ...(init || {}), headers });
    }
    return _nativeFetch(input, init);
  };
}

async function checkBackendHealth(options = {}) {
  const { showErrorOnFail = false } = options;
  try {
    const destVal = destInput ? destInput.value.trim() : '';
    const res = destVal
      ? await fetch(`/api/health?dest_dir=${encodeURIComponent(destVal)}`)
      : await fetch('/api/health');
    const hData = await res.json().catch(() => ({}));
    ffmpegAvailable = Boolean(hData.ffmpeg_available);
    ytdlpAvailable = hData.yt_dlp_available !== undefined ? Boolean(hData.yt_dlp_available) : true;
    downloadDirWritable =
      hData.download_dir_writable !== undefined ? Boolean(hData.download_dir_writable) : true;
    healthDetails = hData.details || {};
    lastHealthData = hData;
    updateFfmpegWarning();
    const isDegraded =
      res.status === 503 ||
      hData.status === 'degraded' ||
      !ffmpegAvailable ||
      !ytdlpAvailable ||
      !downloadDirWritable;
    if (isDegraded) {
      if (!ytdlpAvailable) {
        setBackendStatus('degraded', 'Falta yt-dlp');
      } else if (!downloadDirWritable) {
        setBackendStatus('degraded', 'Sin permiso de escritura');
      } else {
        setBackendStatus('degraded', 'Conectado (sin ffmpeg)');
      }
      return true;
    }
    if (res.ok) {
      setBackendStatus('online', 'Conectado');
      return true;
    }
    setBackendStatus('offline', 'Error del servidor');
    if (showErrorOnFail) {
      showFormError('El servidor local devolvió un error al comprobar su estado.', {
        onRetry: () => checkBackendHealth({ showErrorOnFail: true }),
      });
    }
    return false;
  } catch (_) {
    setBackendStatus('offline', 'Sin conexión');
    if (showErrorOnFail) {
      showFormError('No hay conexión con el servidor local.', {
        onRetry: () => checkBackendHealth({ showErrorOnFail: true }),
      });
    }
    return false;
  }
}

let queueTracksState = [];
let playableQueue = [];
let currentPlayingIndex = -1;

function parseFormatQuality() {
  const raw = (formatQualitySelect && formatQualitySelect.value) || 'mp3:192';
  const [format, quality] = raw.split(':');
  return { format: format || 'mp3', quality: quality || '192' };
}

function getProcessingEngineInfo(format) {
  if (format === 'm4a') {
    return {
      label: 'Motor: yt-dlp nativo (audio original)',
      isNative: true,
    };
  }
  if (!ffmpegAvailable) {
    return {
      label: 'Motor alternativo: yt-dlp nativo (sin ffmpeg)',
      isNative: true,
    };
  }
  return {
    label: 'Motor: ffmpeg / recodificación',
    isNative: false,
  };
}

function updateProcessingEngineBadge(format) {
  if (!processingEngineEl) return;
  const targetFormat = format || parseFormatQuality().format;
  const info = getProcessingEngineInfo(targetFormat);
  processingEngineEl.textContent = info.label;
  processingEngineEl.classList.toggle('is-native', info.isNative);
}

function syncFfmpegFormatOptions() {
  if (!formatQualitySelect) return;
  for (const opt of Array.from(formatQualitySelect.options)) {
    if (opt.value.startsWith('mp3:')) {
      opt.disabled = !ffmpegAvailable;
    }
  }
  if (!ffmpegAvailable && formatQualitySelect.value.startsWith('mp3:')) {
    const fallbackOpt = Array.from(formatQualitySelect.options).find((opt) => !opt.disabled);
    if (fallbackOpt) {
      formatQualitySelect.value = fallbackOpt.value;
    }
  }
}

function updateFfmpegWarning() {
  syncFfmpegFormatOptions();
  if (!ffmpegBanner) return;
  const { format } = parseFormatQuality();
  updateProcessingEngineBadge(format);

  const missingMessages = [];
  const steps = [];

  if (!ffmpegAvailable) {
    const missingBins = [];
    if (healthDetails.ffmpeg === false) missingBins.push('ffmpeg');
    if (healthDetails.ffprobe === false) missingBins.push('ffprobe');
    const binLabel = missingBins.length > 0 ? missingBins.join(' y ') : 'ffmpeg y ffprobe';
    missingMessages.push(
      `Falta ${binLabel} en el PATH. Las opciones de conversión a MP3 están bloqueadas; puedes descargar en M4A · Audio original o instalar ffmpeg.`
    );
    steps.push('Windows: ejecuta "winget install Gyan.FFmpeg" o agrega la carpeta bin de ffmpeg al PATH del sistema.');
    steps.push('macOS: ejecuta "brew install ffmpeg" | Linux (Debian/Ubuntu): "sudo apt install ffmpeg".');
    steps.push('Reinicia la aplicación después de instalar ffmpeg para desbloquear la conversión a MP3.');
  }

  if (!ytdlpAvailable) {
    missingMessages.push('yt-dlp no está disponible en el entorno Python.');
    steps.push('Instala o actualiza yt-dlp con "pip install -U yt-dlp" y reinicia el servidor.');
  }

  if (!downloadDirWritable) {
    const dirPath = lastHealthData.download_dir || (destInput ? destInput.value.trim() : '');
    missingMessages.push(
      `Sin permisos de escritura en la carpeta de descargas${dirPath ? ` (${dirPath})` : ''}.`
    );
    steps.push('Otorga permisos de escritura a la carpeta o selecciona otra carpeta de destino válida.');
  }

  if (missingMessages.length > 0) {
    if (ffmpegWarningText) {
      ffmpegWarningText.textContent = missingMessages.join(' ');
    }
    if (healthRemediationSteps) {
      healthRemediationSteps.replaceChildren();
      for (const stepText of steps) {
        const li = document.createElement('li');
        li.textContent = stepText;
        healthRemediationSteps.appendChild(li);
      }
      healthRemediationSteps.hidden = steps.length === 0;
    }
    ffmpegBanner.classList.add('visible');
  } else {
    if (healthRemediationSteps) {
      healthRemediationSteps.replaceChildren();
      healthRemediationSteps.hidden = true;
    }
    ffmpegBanner.classList.remove('visible');
  }
}

function formatDuration(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num) || num <= 0) return '';
  const mins = Math.floor(num / 60);
  const secs = Math.floor(num % 60);
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

function isValidDirPathString(dir) {
  if (typeof dir !== 'string') return false;
  const trimmed = dir.trim();
  if (!trimmed) return false;
  return /^([A-Za-z]:[\\/]|\\\\|\/|~[\\/])/.test(trimmed);
}

function loadRecentDirs() {
  try {
    const raw = localStorage.getItem(RECENT_DIRS_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter(isValidDirPathString) : [];
  } catch (_) {
    return [];
  }
}

function saveRecentDir(dir) {
  if (!isValidDirPathString(dir)) return;
  const list = loadRecentDirs().filter((d) => d !== dir);
  list.unshift(dir);
  try {
    localStorage.setItem(RECENT_DIRS_KEY, JSON.stringify(list.slice(0, 5)));
  } catch (_) {}
  renderRecentDirChips();
}

function renderRecentDirChips() {
  if (!recentDirsChips) return;
  const dirs = loadRecentDirs();
  recentDirsChips.replaceChildren();
  for (const dir of dirs) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'chip-btn';
    btn.title = dir;
    btn.textContent = dir.split(/[\\/]/).filter(Boolean).pop() || dir;
    btn.addEventListener('click', () => {
      destInput.value = dir;
    });
    recentDirsChips.appendChild(btn);
  }
}

const NOISE_TAG_RE = /\s*[\(\[]\s*(?:(?:official\s+)?(?:music\s+|lyric\s+)?video(?:\s+oficial)?|(?:official\s+)?audio(?:\s+oficial)?|video\s+oficial|audio\s+oficial|lyrics?|letra|hd|4k|hq|uhd)\s*[\)\]]/gi;
const PLACEHOLDER_TITLE_RE = /^(?:undefined|null|none|entry-\d+|track-\d+)$/i;

function cleanTrackTitle(title) {
  const raw = String(title || '').trim();
  if (!raw) return '';
  const cleaned = raw.replace(NOISE_TAG_RE, ' ').replace(/\s+/g, ' ').trim();
  return cleaned || raw;
}

function isPlaceholderTitle(title) {
  const s = String(title || '').trim();
  if (!s) return true;
  if (PLACEHOLDER_TITLE_RE.test(s)) return true;
  if (/^https?:\/\//i.test(s)) return true;
  return false;
}

function resolveHistoryTitle(item) {
  const candidates = [item.title, item.file_name, item.playlist_title];
  for (const cand of candidates) {
    if (!isPlaceholderTitle(cand)) {
      return cleanTrackTitle(cand);
    }
  }
  return 'Pista descargada';
}

function loadHistory() {
  try {
    const raw = localStorage.getItem(HISTORY_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((it) => it && typeof it === 'object' && !PLACEHOLDER_TITLE_RE.test(String(it.title || '').trim()));
  } catch (_) {
    return [];
  }
}

function saveHistory(items) {
  try {
    localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(items.slice(0, 50)));
  } catch (_) {}
}

function updateDownloadedCounter(items) {
  if (!downloadedCountEl) return;
  const completedCount = items.filter((item) => item.status === 'completed').length;
  downloadedCountEl.textContent = String(completedCount);
}

function parseTrackNumber(fileName, trackIndex) {
  const match = String(fileName || '').match(/^(\d{1,3})\s*-\s*/);
  if (match) return `#${match[1].padStart(2, '0')}`;
  return `#${String(trackIndex + 1).padStart(2, '0')}`;
}

function refreshPlaylistFilterOptions(items) {
  if (!historyPlaylistFilter) return;
  const currentVal = historyPlaylistFilter.value;
  const playlists = Array.from(
    new Set(items.map((it) => it.playlist_title).filter((v) => typeof v === 'string' && v.trim()))
  );
  historyPlaylistFilter.replaceChildren();
  const defaultOpt = document.createElement('option');
  defaultOpt.value = '';
  defaultOpt.textContent = 'Todas las playlists';
  historyPlaylistFilter.appendChild(defaultOpt);
  for (const pl of playlists) {
    const opt = document.createElement('option');
    opt.value = pl;
    opt.textContent = pl;
    historyPlaylistFilter.appendChild(opt);
  }
  if (playlists.includes(currentVal)) {
    historyPlaylistFilter.value = currentVal;
  }
}

function renderHistory() {
  if (!historyList) return;
  const allItems = loadHistory();
  updateDownloadedCounter(allItems);
  refreshPlaylistFilterOptions(allItems);

  const query = ((historySearch && historySearch.value) || '').trim().toLowerCase();
  const plFilter = (historyPlaylistFilter && historyPlaylistFilter.value) || '';

  const filtered = allItems
    .filter((item) => {
      const status = (item.status || '').toLowerCase();
      if (status !== 'completed' && status !== 'failed') return false;
      if (plFilter && item.playlist_title !== plFilter) return false;
      if (query) {
        const hay = `${item.title || ''} ${item.author || ''} ${item.playlist_title || ''}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    })
    .sort((a, b) => Number(b.created_at || b.timestamp || 0) - Number(a.created_at || a.timestamp || 0));

  playableQueue = filtered.filter((item) => item.audio_url && item.status === 'completed');
  updatePlayerButtons();

  historyList.replaceChildren();
  if (showMoreHistoryBtn) {
    showMoreHistoryBtn.hidden = filtered.length <= historyDisplayLimit;
  }
  if (filtered.length === 0) {
    const empty = document.createElement('li');
    empty.className = 'sub';
    empty.textContent = allItems.length === 0
      ? 'Aún no hay descargas en el historial.'
      : 'No hay pistas que coincidan con el filtro.';
    historyList.appendChild(empty);
    return;
  }

  for (const item of filtered.slice(0, historyDisplayLimit)) {
    const li = document.createElement('li');
    const isPlayingThis =
      currentPlayingIndex >= 0 &&
      playableQueue[currentPlayingIndex] &&
      playableQueue[currentPlayingIndex].id === item.id;
    li.className = `history-item${isPlayingThis ? ' active-playing' : ''}`;

    const row = document.createElement('div');
    row.className = 'history-card-row';

    const img = document.createElement('img');
    img.className = 'history-thumb';
    img.alt = item.title || 'Portada';
    attachCoverErrorHandler(img);
    setImageSource(img, item.thumbnail_url || '');
    row.appendChild(img);

    const details = document.createElement('div');
    details.className = 'history-details';

    const top = document.createElement('div');
    top.className = 'history-item-top';

    const title = document.createElement('span');
    title.className = 'history-title';
    const trackPrefix = item.track_number ? `${item.track_number} ` : '';
    const displayTitle = resolveHistoryTitle(item);
    title.textContent = `${trackPrefix}${displayTitle}`;

    const badge = document.createElement('span');
    badge.className = `badge ${item.status || 'pending'}`;
    badge.textContent = item.status || 'pending';

    top.appendChild(title);
    top.appendChild(badge);

    const meta = document.createElement('div');
    meta.className = 'history-meta';
    const qualityLabel = item.quality === 'best' ? 'Audio original' : `${item.quality || '192'} kbps`;
    const artistPart = item.author ? `${item.author} • ` : '';
    const plPart = item.playlist_title ? `${item.playlist_title} • ` : '';
    meta.textContent = `${plPart}${artistPart}${(item.format || 'mp3').toUpperCase()} (${qualityLabel})${item.summary ? ` • ${item.summary}` : ''}`;

    details.appendChild(top);
    details.appendChild(meta);
    row.appendChild(details);

    if (item.audio_url && item.status === 'completed') {
      const itemActions = document.createElement('div');
      itemActions.className = 'history-item-actions';

      const playBtn = document.createElement('button');
      playBtn.type = 'button';
      playBtn.className = 'btn-secondary btn-xs';
      playBtn.textContent = isPlayingThis && !globalAudio.paused ? 'Pausar' : 'Reproducir';
      playBtn.addEventListener('click', () => {
        const idx = playableQueue.findIndex((p) => p.id === item.id);
        if (idx >= 0) {
          if (idx === currentPlayingIndex && !globalAudio.paused) {
            globalAudio.pause();
          } else {
            playTrackAtIndex(idx);
          }
        }
      });
      itemActions.appendChild(playBtn);

      const dlLink = document.createElement('a');
      dlLink.className = 'btn-secondary btn-xs';
      dlLink.href = `${item.audio_url}?download=1`;
      dlLink.download = '';
      dlLink.textContent = 'Descargar';
      itemActions.appendChild(dlLink);

      row.appendChild(itemActions);
    } else if ((item.status === 'failed' || item.status === 'cancelled') && item.job_id) {
      const itemActions = document.createElement('div');
      itemActions.className = 'history-item-actions';

      const histRetryBtn = document.createElement('button');
      histRetryBtn.type = 'button';
      histRetryBtn.className = 'btn-secondary btn-xs';
      histRetryBtn.textContent = 'Reintentar';
      histRetryBtn.addEventListener('click', () => {
        retryJob(item.job_id);
      });
      itemActions.appendChild(histRetryBtn);
      row.appendChild(itemActions);
    }

    li.appendChild(row);
    historyList.appendChild(li);
  }
}

function upsertHistory(entry) {
  const items = loadHistory();
  const idx = items.findIndex((item) => item.id === entry.id || (item.job_id && item.job_id === entry.job_id && !entry.id));
  if (idx >= 0) {
    items[idx] = { ...items[idx], ...entry };
  } else {
    items.unshift(entry);
  }
  saveHistory(items);
  renderHistory();
}

function playTrackAtIndex(idx) {
  if (idx < 0 || idx >= playableQueue.length) return;
  currentPlayingIndex = idx;
  const track = playableQueue[idx];
  globalAudio.src = track.audio_url;
  globalAudio.play().catch(() => {});
  if (playerTitle) playerTitle.textContent = track.title || 'Sin título';
  if (playerArtist) playerArtist.textContent = track.author || track.playlist_title || 'Descarga local';
  if (playerThumb) {
    setImageSource(playerThumb, track.thumbnail_url || '');
    playerThumb.style.display = 'block';
  }
  updatePlayerButtons();
  renderHistory();
}

function updatePlayerButtons() {
  const hasQueue = playableQueue.length > 0;
  if (playerPlayBtn) {
    playerPlayBtn.disabled = !hasQueue;
    playerPlayBtn.textContent = !globalAudio.paused && currentPlayingIndex >= 0 ? 'Pausar' : 'Reproducir';
  }
  if (playerPrevBtn) playerPrevBtn.disabled = !hasQueue || currentPlayingIndex <= 0;
  if (playerNextBtn) playerNextBtn.disabled = !hasQueue || currentPlayingIndex >= playableQueue.length - 1;
  if (playerSeek) playerSeek.disabled = currentPlayingIndex < 0;
}

if (playerPlayBtn) {
  playerPlayBtn.addEventListener('click', () => {
    if (currentPlayingIndex < 0 && playableQueue.length > 0) {
      playTrackAtIndex(0);
    } else if (globalAudio.paused) {
      globalAudio.play().catch(() => {});
    } else {
      globalAudio.pause();
    }
  });
}

if (playerPrevBtn) {
  playerPrevBtn.addEventListener('click', () => {
    if (currentPlayingIndex > 0) playTrackAtIndex(currentPlayingIndex - 1);
  });
}

if (playerNextBtn) {
  playerNextBtn.addEventListener('click', () => {
    if (currentPlayingIndex < playableQueue.length - 1) playTrackAtIndex(currentPlayingIndex + 1);
  });
}

if (playerSeek) {
  playerSeek.addEventListener('input', () => {
    if (Number.isFinite(globalAudio.duration) && globalAudio.duration > 0) {
      globalAudio.currentTime = (Number(playerSeek.value) / 100) * globalAudio.duration;
    }
  });
}

globalAudio.addEventListener('play', updatePlayerButtons);
globalAudio.addEventListener('pause', () => {
  updatePlayerButtons();
  renderHistory();
});
globalAudio.addEventListener('timeupdate', () => {
  const dur = globalAudio.duration || 0;
  const cur = globalAudio.currentTime || 0;
  if (playerSeek && dur > 0) {
    playerSeek.value = String((cur / dur) * 100);
  }
  if (playerTime) {
    playerTime.textContent = `${formatDuration(cur) || '0:00'} / ${formatDuration(dur) || '0:00'}`;
  }
});
globalAudio.addEventListener('ended', () => {
  if (currentPlayingIndex >= 0 && currentPlayingIndex < playableQueue.length - 1) {
    playTrackAtIndex(currentPlayingIndex + 1);
  } else {
    updatePlayerButtons();
    renderHistory();
  }
});

function updateSelectedTracksSummary() {
  if (!previewTracksList || !selectedTracksSummary) return;
  const boxes = Array.from(previewTracksList.querySelectorAll('input[type="checkbox"]'));
  const checked = boxes.filter((b) => b.checked).length;
  selectedTracksSummary.textContent = `${checked} de ${boxes.length} seleccionadas`;
}

function renderPreviewTracks(tracks) {
  if (!trackSelectorDetails || !previewTracksList) return;
  previewTracksList.replaceChildren();
  if (!Array.isArray(tracks) || tracks.length === 0) {
    trackSelectorDetails.classList.remove('visible');
    return;
  }

  for (const track of tracks) {
    const li = document.createElement('li');
    li.className = 'preview-track-item';

    const label = document.createElement('label');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = true;
    cb.value = String(track.index);
    cb.dataset.title = track.title || '';
    cb.addEventListener('change', updateSelectedTracksSummary);

    label.appendChild(cb);

    const thumbUrl = track.thumbnail || track.thumbnail_url;
    if (thumbUrl) {
      const img = document.createElement('img');
      img.className = 'preview-track-thumb';
      img.alt = '';
      attachCoverErrorHandler(img);
      setImageSource(img, thumbUrl);
      label.appendChild(img);
    }

    const span = document.createElement('span');
    span.className = 'preview-track-title';
    span.textContent = `${String(track.index).padStart(2, '0')} - ${track.title || 'Sin título'}`;
    label.appendChild(span);

    if (track.already_downloaded) {
      li.classList.add('is-already-downloaded');
      const dupBadge = document.createElement('span');
      dupBadge.className = 'badge badge-downloaded';
      dupBadge.textContent = 'Ya descargada';
      label.appendChild(dupBadge);
    }

    const dur = formatDuration(track.duration);
    if (dur) {
      const durEl = document.createElement('span');
      durEl.className = 'sub';
      durEl.textContent = dur;
      label.appendChild(durEl);
    }

    li.appendChild(label);
    previewTracksList.appendChild(li);
  }

  trackSelectorDetails.classList.add('visible');
  updateSelectedTracksSummary();
}

function getSelectedTrackIndices() {
  if (!previewTracksList) return null;
  const boxes = Array.from(previewTracksList.querySelectorAll('input[type="checkbox"]'));
  if (boxes.length === 0) return null;
  const checked = boxes.filter((b) => b.checked).map((b) => Number(b.value));
  return checked;
}

if (selectAllTracksBtn) {
  selectAllTracksBtn.addEventListener('click', () => {
    previewTracksList.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      cb.checked = true;
    });
    updateSelectedTracksSummary();
  });
}

if (selectNoneTracksBtn) {
  selectNoneTracksBtn.addEventListener('click', () => {
    previewTracksList.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      cb.checked = false;
    });
    updateSelectedTracksSummary();
  });
}

function getQueueTrackCategory(item) {
  const st = String((item && item.status) || 'queued').toLowerCase();
  if (st === 'active' || st === 'downloading' || st === 'postprocessing' || st === 'extracting') {
    return 'active';
  }
  if (st === 'completed' || st === 'skipped') {
    return 'completed';
  }
  if (st === 'failed' || st === 'error') {
    return 'failed';
  }
  return 'queued';
}

function formatDurationXmYs(ms) {
  const totalSec = Math.max(0, Math.round(Number(ms || 0) / 1000));
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}m ${secs}s`;
}

function getStageLabel(phase, status, message) {
  const p = String(phase || '').toLowerCase();
  const s = String(status || '').toLowerCase();
  const m = String(message || '').toLowerCase();
  if (m.includes('etiquet') || m.includes('metadata') || m.includes('embedthumbnail')) {
    return 'Etiquetando';
  }
  if (s === 'postprocessing' || p === 'ffmpeg' || p === 'postprocessing' || m.includes('ffmpeg') || m.includes('convirtiendo')) {
    return 'FFmpeg';
  }
  if (p === 'extracting' || m.includes('extrayendo') || m.includes('resolviendo')) {
    return 'Extrayendo';
  }
  if (s === 'retrying') {
    return 'Reintentando';
  }
  return 'Descargando';
}

function explainFailureInSpanish(rawReason) {
  const r = String(rawReason || '').toLowerCase();
  if (r.includes('requested format is not available')) {
    return 'Formato de audio no disponible en este enlace; puedes buscar una alternativa equivalente.';
  }
  if (r.includes('429') || r.includes('too many requests') || r.includes('rate limit')) {
    return 'YouTube limitó temporalmente las peticiones (HTTP 429). Reintenta en unos segundos.';
  }
  if (r.includes('private') || r.includes('unavailable') || r.includes('removed')) {
    return 'El video no está disponible o es privado en YouTube.';
  }
  if (r.includes('sign in') || r.includes('bot') || r.includes('403') || r.includes('cookies')) {
    return 'YouTube solicitó verificación o cookies para este enlace.';
  }
  if (r.includes('ffmpeg') || r.includes('ffprobe')) {
    return 'Error al procesar o convertir el audio con FFmpeg.';
  }
  if (r.includes('stalled') || r.includes('timeout')) {
    return 'La descarga se detuvo por falta de respuesta de red.';
  }
  return rawReason ? String(rawReason).slice(0, 140) : 'No se pudo completar la descarga.';
}

function updateLiveQueueToolbar(counts) {
  if (liveQueueToolbar) {
    liveQueueToolbar.hidden = false;
  }
  if (liveQueueFilters) {
    const labelMap = {
      active: `En curso (${counts.active})`,
      queued: `En cola (${counts.queued})`,
      completed: `Completadas (${counts.completed})`,
      failed: `Fallidas (${counts.failed})`,
    };
    const btns = liveQueueFilters.querySelectorAll('.queue-filter-btn');
    for (const btn of btns) {
      const key = btn.getAttribute('data-queue-filter') || 'active';
      if (labelMap[key]) btn.textContent = labelMap[key];
      btn.classList.toggle('is-active', key === activeQueueFilter);
      btn.setAttribute('aria-selected', String(key === activeQueueFilter));
    }
  }
  if (retryFailedTracksBtn) {
    retryFailedTracksBtn.hidden = counts.failed === 0;
  }
  if (pauseQueueBtn) {
    pauseQueueBtn.textContent = isQueuePaused ? 'Reanudar cola' : 'Pausar cola';
    pauseQueueBtn.classList.toggle('is-paused', isQueuePaused);
  }
}

function renderActiveWorkerCards(workers) {
  if (!activeWorkersCards) return;
  const showCards = activeQueueFilter === 'active';
  activeWorkersCards.hidden = !showCards;
  activeWorkersCards.replaceChildren();
  if (!showCards) return;

  const list = Array.isArray(workers) ? workers : [];
  const activeWorkers = list.filter((w) => w && w.status && w.status !== 'idle');

  if (activeWorkers.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'sub monitor-empty-msg';
    empty.textContent = isQueuePaused
      ? 'Cola pausada. Pulsa "Reanudar cola" para continuar.'
      : 'Sin descargas activas en este momento.';
    activeWorkersCards.appendChild(empty);
    return;
  }

  for (const w of activeWorkers) {
    const wid = w.worker_id || 1;
    const stage = getStageLabel(w.phase, w.status, w.message);
    const attempt = Number(w.attempt || 1);
    const maxAttempts = Number(w.max_attempts || 3);
    const pctMatch = String(w.message || '').match(/(\d{1,3})%/);
    const rawPct = w.progress !== undefined && w.progress !== null
      ? Number(w.progress)
      : (pctMatch ? Number(pctMatch[1]) : 0);
    const pct = Math.max(0, Math.min(100, Math.round(rawPct)));
    const trackLabel = String(w.current_track || '').trim() || 'Preparando pista...';

    const card = document.createElement('div');
    card.className = 'worker-card';

    const top = document.createElement('div');
    top.className = 'worker-card-top';

    const titleEl = document.createElement('strong');
    titleEl.className = 'worker-card-title';
    titleEl.textContent = trackLabel;

    const badges = document.createElement('div');
    badges.className = 'worker-card-badges';

    const widBadge = document.createElement('span');
    widBadge.className = 'badge';
    widBadge.textContent = `Worker #${wid}`;

    const stageBadge = document.createElement('span');
    stageBadge.className = 'badge badge-accent';
    stageBadge.textContent = stage;

    const attemptBadge = document.createElement('span');
    attemptBadge.className = 'badge';
    attemptBadge.textContent = `Intento ${attempt}/${maxAttempts}`;

    badges.append(widBadge, stageBadge, attemptBadge);
    top.append(titleEl, badges);

    const progRow = document.createElement('div');
    progRow.className = 'worker-card-progress';

    const prog = document.createElement('progress');
    prog.max = 100;
    prog.value = pct;

    const pctSpan = document.createElement('span');
    pctSpan.className = 'worker-card-pct';
    pctSpan.textContent = `${pct}%`;

    progRow.append(prog, pctSpan);
    card.append(top, progRow);
    activeWorkersCards.appendChild(card);
  }
}

function renderWorkerActivityLine(workers) {
  if (!workerActivityLine) return;
  const list = Array.isArray(workers) ? workers : [];
  renderActiveWorkerCards(list);
  if (list.length === 0) {
    workerActivityLine.textContent = '';
    return;
  }
  const activeWorkers = list.filter((w) => w && w.status && w.status !== 'idle');
  if (activeWorkers.length === 0) {
    workerActivityLine.textContent = '';
    return;
  }
  const parts = activeWorkers.map((w) => {
    const wid = w.worker_id || 1;
    const stage = getStageLabel(w.phase, w.status, w.message);
    const rawTrack = String(w.current_track || '').trim();
    const shortTrack = rawTrack.length > 26 ? `${rawTrack.slice(0, 25)}…` : rawTrack;
    const pctMatch = String(w.message || '').match(/(\d{1,3})%/);
    const pctPart = pctMatch ? ` (${pctMatch[1]}%)` : '';
    const trackPart = shortTrack ? ` ${shortTrack}` : '';
    return `Worker #${wid}: ${stage}${trackPart}${pctPart}`;
  });
  workerActivityLine.textContent = parts.join(' · ');
}

function renderLiveTrackQueue() {
  if (!liveTrackQueue) return;
  const workersList = (lastTelemetryData && Array.isArray(lastTelemetryData.workers))
    ? lastTelemetryData.workers
    : [];
  const activeWorkers = workersList.filter((w) => w && w.status && w.status !== 'idle');
  renderActiveWorkerCards(workersList);

  const counts = {
    active: activeWorkers.length,
    queued: 0,
    completed: 0,
    failed: 0,
  };
  for (const item of queueTracksState) {
    const cat = getQueueTrackCategory(item);
    if (cat === 'active') {
      if (activeWorkers.length === 0) counts.active += 1;
    } else if (counts[cat] !== undefined) {
      counts[cat] += 1;
    }
  }
  updateLiveQueueToolbar(counts);

  liveTrackQueue.replaceChildren();
  if (activeQueueFilter === 'active') {
    liveTrackQueue.hidden = true;
    return;
  }
  liveTrackQueue.hidden = false;

  const visibleItems = queueTracksState.filter((item) => getQueueTrackCategory(item) === activeQueueFilter);

  if (visibleItems.length === 0) {
    const emptyLi = document.createElement('li');
    emptyLi.className = 'live-queue-empty sub';
    const emptyMessages = {
      queued: 'No hay pistas pendientes en cola.',
      completed: 'Aún no hay pistas completadas en esta sesión.',
      failed: 'No hay pistas fallidas.',
    };
    emptyLi.textContent = emptyMessages[activeQueueFilter] || 'Sin elementos.';
    liveTrackQueue.appendChild(emptyLi);
    return;
  }

  visibleItems.forEach((item, visibleIdx) => {
    const li = document.createElement('li');
    li.className = 'live-queue-item';

    const infoCol = document.createElement('div');
    infoCol.className = 'live-queue-info-col';

    const titleRow = document.createElement('div');
    titleRow.className = 'live-queue-title-row';

    if (activeQueueFilter === 'queued') {
      const posBadge = document.createElement('span');
      posBadge.className = 'badge queue-pos-badge';
      posBadge.textContent = `#${visibleIdx + 1}`;
      titleRow.appendChild(posBadge);
    }

    const title = document.createElement('span');
    title.className = 'live-queue-title';
    title.textContent = item.title;
    titleRow.appendChild(title);
    infoCol.appendChild(titleRow);

    if (item.status === 'failed') {
      const errDetail = document.createElement('span');
      errDetail.className = 'live-queue-error';
      errDetail.textContent = explainFailureInSpanish(item.reason);
      infoCol.appendChild(errDetail);
    }

    const altContainer = document.createElement('div');
    altContainer.className = 'alt-results-container';
    altContainer.hidden = true;
    infoCol.appendChild(altContainer);

    const actions = document.createElement('div');
    actions.className = 'live-queue-actions';

    if (activeQueueFilter !== 'failed') {
      const badge = document.createElement('span');
      badge.className = `badge ${item.badgeClass || ''}`;
      badge.textContent = activeQueueFilter === 'queued' ? 'En cola' : item.label;
      actions.appendChild(badge);
    }

    if (activeQueueFilter === 'queued') {
      const prioBtn = document.createElement('button');
      prioBtn.type = 'button';
      prioBtn.className = 'btn-secondary btn-xs';
      prioBtn.textContent = 'Priorizar';
      prioBtn.addEventListener('click', async () => {
        if (item.jobId) {
          try {
            await fetch(`/api/jobs/${encodeURIComponent(item.jobId)}/prioritize`, {
              method: 'POST',
              headers: { 'X-CSRF-Token': csrfToken },
            });
          } catch (_) {}
        }
        const idxInAll = queueTracksState.indexOf(item);
        if (idxInAll > 0) {
          queueTracksState.splice(idxInAll, 1);
          queueTracksState.unshift(item);
          renderLiveTrackQueue();
        }
      });
      actions.appendChild(prioBtn);
    }

    if (item.status === 'failed') {
      if (item.retryPayload) {
        const retryBtn = document.createElement('button');
        retryBtn.type = 'button';
        retryBtn.className = 'btn-secondary btn-xs';
        retryBtn.textContent = 'Reintentar';
        retryBtn.addEventListener('click', () => {
          submitDownloadJob(item.retryPayload);
        });
        actions.appendChild(retryBtn);
      }

      const altBtn = document.createElement('button');
      altBtn.type = 'button';
      altBtn.className = 'btn-secondary btn-xs';
      altBtn.textContent = 'Buscar alternativa';
      altBtn.addEventListener('click', async () => {
        setButtonLoading(altBtn, true, 'Buscando...');
        try {
          const res = await fetch('/api/search-alternative', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
            body: JSON.stringify({
              title: item.rawTitle || item.title,
              artist: item.artist || '',
            }),
          });
          const data = res.ok ? await res.json() : { results: [] };
          const results = Array.isArray(data.results) ? data.results : [];
          altContainer.replaceChildren();
          altContainer.hidden = false;
          if (results.length === 0) {
            const msg = document.createElement('span');
            msg.className = 'sub';
            msg.textContent = 'No se encontraron alternativas en YouTube Music.';
            altContainer.appendChild(msg);
          } else {
            for (const cand of results.slice(0, 3)) {
              const row = document.createElement('div');
              row.className = 'alt-candidate-row';
              const label = document.createElement('span');
              label.className = 'sub';
              label.textContent = `${cand.title}${cand.artist ? ` — ${cand.artist}` : ''}`;
              const dlBtn = document.createElement('button');
              dlBtn.type = 'button';
              dlBtn.className = 'btn-secondary btn-xs';
              dlBtn.textContent = 'Descargar';
              dlBtn.addEventListener('click', () => {
                const base = item.retryPayload || (currentJobMeta && currentJobMeta.requestPayload) || {};
                const parsedFmt = parseFormatQuality();
                submitDownloadJob({
                  url: cand.url,
                  dest_dir: base.dest_dir || (destInput ? destInput.value.trim() : ''),
                  format: base.format || parsedFmt.format || 'mp3',
                  quality: base.quality || parsedFmt.quality || '192',
                  skip_duplicates: false,
                  tracks: [{ index: 1, id: cand.id, title: cand.title, artist: cand.artist || '', url: cand.url }],
                });
              });
              row.append(label, dlBtn);
              altContainer.appendChild(row);
            }
          }
        } finally {
          setButtonLoading(altBtn, false);
        }
      });
      actions.appendChild(altBtn);

      const dismissBtn = document.createElement('button');
      dismissBtn.type = 'button';
      dismissBtn.className = 'btn-secondary btn-xs';
      dismissBtn.textContent = 'Descartar';
      dismissBtn.addEventListener('click', async () => {
        queueTracksState = queueTracksState.filter((q) => q !== item);
        renderLiveTrackQueue();
        try {
          await fetch('/api/telemetry/dismiss-failed', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
            body: JSON.stringify({
              job_id: item.jobId || currentJobId || lastFinishedJobId || '',
              video_id: item.id || '',
              url: item.url || '',
            }),
          });
          await loadTelemetry();
        } catch (_) {}
      });
      actions.appendChild(dismissBtn);
    }

    li.append(infoCol, actions);
    liveTrackQueue.appendChild(li);
  });
}

if (pauseQueueBtn) {
  pauseQueueBtn.addEventListener('click', async () => {
    const endpoint = isQueuePaused ? '/api/queue/resume' : '/api/queue/pause';
    try {
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'X-CSRF-Token': csrfToken },
      });
      if (res.ok) {
        const data = await res.json();
        isQueuePaused = Boolean(data.paused);
        renderLiveTrackQueue();
      }
    } catch (_) {}
  });
}

if (liveQueueFilters) {
  liveQueueFilters.addEventListener('click', (e) => {
    const btn = e.target.closest('.queue-filter-btn');
    if (!btn) return;
    activeQueueFilter = btn.getAttribute('data-queue-filter') || 'all';
    renderLiveTrackQueue();
  });
}

if (retryFailedTracksBtn) {
  retryFailedTracksBtn.addEventListener('click', async () => {
    const failedItems = queueTracksState.filter((item) => item.status === 'failed');
    if (failedItems.length === 0) return;
    const basePayload = (currentJobMeta && currentJobMeta.requestPayload) || failedItems[0].retryPayload;
    if (!basePayload) return;
    const tracksToRetry = failedItems
      .filter((item) => item.url)
      .map((item, idx) => ({
        index: item.index || idx + 1,
        id: item.id || '',
        title: item.rawTitle || item.title,
        url: item.url,
      }));
    const retryPayload = tracksToRetry.length > 0
      ? {
          ...basePayload,
          selected_tracks: undefined,
          tracks: tracksToRetry,
        }
      : failedItems[0].retryPayload;
    if (!retryPayload) return;
    queueTracksState = queueTracksState.map((item) =>
      item.status === 'failed'
        ? { ...item, status: 'queued', label: 'En cola', badgeClass: '', reason: '' }
        : item
    );
    activeQueueFilter = 'active';
    renderLiveTrackQueue();
    await submitDownloadJob(retryPayload);
  });
}

function resolveGranularTrackState(snapshot) {
  const status = String((snapshot && snapshot.status) || '').toLowerCase();
  const phase = String((snapshot && snapshot.phase) || '').toLowerCase();
  const msg = String((snapshot && snapshot.message) || '').toLowerCase();
  const pct = Math.max(0, Math.min(100, Math.round(Number((snapshot && snapshot.progress) || 0))));

  if (phase === 'extracting' || msg.includes('extrayendo') || msg.includes('resolviendo')) {
    return { status: 'downloading', label: 'Extrayendo enlace', badgeClass: 'badge-accent' };
  }
  if (status === 'postprocessing' || phase === 'ffmpeg' || phase === 'postprocessing' || msg.includes('ffmpeg') || msg.includes('convirtiendo')) {
    return { status: 'downloading', label: 'Convirtiendo FFmpeg', badgeClass: 'badge-accent' };
  }
  return {
    status: 'downloading',
    label: pct > 0 ? `Descargando (${pct}%)` : 'Descargando',
    badgeClass: 'badge-accent',
  };
}

function updateLiveQueueForProgress(currentTrackName, snapshot) {
  if (!currentTrackName || queueTracksState.length === 0) return;
  const activeState = resolveGranularTrackState(snapshot);
  let found = false;
  queueTracksState = queueTracksState.map((item) => {
    if (item.title === currentTrackName || (item.rawTitle && currentTrackName.includes(item.rawTitle))) {
      found = true;
      return { ...item, ...activeState };
    }
    if (!found && item.status === 'downloading') {
      return { ...item, status: 'completed', label: 'Completado', badgeClass: 'completed' };
    }
    return item;
  });
  renderLiveTrackQueue();
}

function finalizeLiveQueueFromManifest(manifest, retryBasePayload) {
  const tracks = (manifest && manifest.tracks) || [];
  if (tracks.length === 0) return;
  const previousQueue = Array.isArray(queueTracksState) ? queueTracksState : [];
  queueTracksState = tracks.map((t, idx) => {
    const prev =
      previousQueue.find((item) => item.id && t.track_id && item.id === t.track_id) ||
      previousQueue[idx] ||
      null;
    const isSyntheticTitle = !t.title || /^(entry|track)-\d+$/i.test(String(t.title).trim());
    const resolvedTitle =
      isSyntheticTitle && prev && prev.title
        ? prev.title
        : (prev && prev.rawTitle && t.title === prev.rawTitle ? prev.title : (t.title || (prev && prev.title) || `Pista ${idx + 1}`));
    const resolvedRawTitle =
      isSyntheticTitle && prev && prev.rawTitle
        ? prev.rawTitle
        : (t.title || (prev && prev.rawTitle) || resolvedTitle);
    const trackUrl = t.url || (prev && prev.url) || '';

    if (t.status === 'downloaded') {
      return {
        id: t.track_id || (prev && prev.id),
        index: prev && prev.index,
        url: trackUrl,
        title: resolvedTitle,
        rawTitle: resolvedRawTitle,
        status: 'completed',
        label: 'Completado',
        badgeClass: 'completed',
      };
    }
    if (t.status === 'skipped') {
      return {
        id: t.track_id || (prev && prev.id),
        index: prev && prev.index,
        url: trackUrl,
        title: resolvedTitle,
        rawTitle: resolvedRawTitle,
        status: 'skipped',
        label: 'Omitido (ya existe)',
        badgeClass: '',
      };
    }
    const perTrackRetry =
      retryBasePayload && trackUrl
        ? {
            ...retryBasePayload,
            url: trackUrl,
            selected_tracks: undefined,
            tracks: [{ index: 1, id: t.track_id || (prev && prev.id), title: resolvedRawTitle, url: trackUrl }],
          }
        : retryBasePayload;
    const shortReason = String(t.reason || 'Fallo en la descarga').trim().slice(0, 60);
    return {
      id: t.track_id || (prev && prev.id),
      index: prev && prev.index,
      url: trackUrl,
      title: resolvedTitle,
      rawTitle: resolvedRawTitle,
      status: 'failed',
      label: `Error: ${shortReason}`,
      badgeClass: 'failed',
      reason: t.reason || '',
      retryPayload: perTrackRetry,
    };
  });
  renderLiveTrackQueue();
}

async function fetchPreview(url, options = {}) {
  const { refresh = false } = options;
  if (previewAbortController) {
    previewAbortController.abort();
    previewAbortController = null;
  }
  if (!url || !/^https?:\/\//i.test(url)) {
    if (previewLoading) previewLoading.hidden = true;
    if (previewAlreadyDownloaded) previewAlreadyDownloaded.hidden = true;
    previewCard.classList.remove('visible', 'is-loading');
    previewCard.removeAttribute('aria-busy');
    currentPreview = null;
    renderPreviewTracks([]);
    return;
  }
  previewAbortController = new AbortController();
  const { signal } = previewAbortController;
  if (previewLoading) previewLoading.hidden = false;
  previewCard.classList.add('visible', 'is-loading');
  previewCard.setAttribute('aria-busy', 'true');
  try {
    const cacheBust = Date.now();
    const { format } = parseFormatQuality();
    const res = await fetch(`/api/preview?_t=${cacheBust}`, {
      method: 'POST',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/json',
        'Cache-Control': 'no-cache',
        'X-CSRF-Token': csrfToken,
      },
      body: JSON.stringify({ url, format, refresh: Boolean(refresh), _t: cacheBust }),
      signal,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      previewCard.classList.remove('visible', 'is-loading');
      currentPreview = null;
      renderPreviewTracks([]);
      showFormError(err.error || 'No se pudo obtener la vista previa de la URL.', {
        onRetry: () => fetchPreview(url, options),
      });
      return;
    }
    const data = await res.json();
    clearFormError();
    currentPreview = data;
    previewTitle.textContent = data.title || 'Sin título';
    previewAuthor.textContent = data.author || data.channel || data.uploader || '';
    previewType.textContent = data.is_playlist ? 'Playlist' : 'Canción';
    const count = Number(data.track_count || 1);
    previewCount.textContent = count === 1 ? '1 pista' : `${count} pistas`;
    if (previewAlreadyDownloaded) {
      previewAlreadyDownloaded.hidden = !(!data.is_playlist && data.already_downloaded);
    }
    setImageSource(previewThumb, data.thumbnail || data.thumbnail_url || '');
    previewThumb.style.display = 'block';
    renderPreviewTracks(data.tracks || []);
    previewCard.classList.remove('is-loading');
    previewCard.classList.add('visible');
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    previewCard.classList.remove('visible', 'is-loading');
    setBackendStatus('offline', 'Sin conexión');
    showFormError('No se pudo conectar con el servidor para obtener la vista previa.', {
      onRetry: () => fetchPreview(url, options),
    });
  } finally {
    if (previewLoading) previewLoading.hidden = true;
    previewCard.removeAttribute('aria-busy');
  }
}

function renderMultiPreviewCards(urls) {
  if (!multiPreviewList) return;
  if (!Array.isArray(urls) || urls.length <= 1) {
    multiPreviewList.hidden = true;
    multiPreviewList.replaceChildren();
    return;
  }
  if (previewCard) {
    previewCard.classList.remove('visible', 'is-loading');
    previewCard.removeAttribute('aria-busy');
  }
  multiPreviewList.hidden = false;
  multiPreviewList.replaceChildren();

  urls.forEach((url) => {
    const entry = multiPreviewMap.get(url);
    const card = document.createElement('div');
    card.className = 'multi-preview-card';

    const thumb = document.createElement('img');
    thumb.className = 'preview-thumb';
    thumb.alt = 'Portada';
    attachCoverErrorHandler(thumb);
    setImageSource(thumb, (entry && (entry.thumbnail || entry.thumbnail_url)) || '');
    card.appendChild(thumb);

    const meta = document.createElement('div');
    meta.className = 'preview-meta';

    const titleEl = document.createElement('strong');
    titleEl.className = 'preview-title';
    if (!entry || entry.loading) {
      titleEl.textContent = 'Cargando vista previa...';
    } else if (entry.error) {
      titleEl.textContent = entry.error;
    } else {
      titleEl.textContent = cleanTrackTitle(entry.title || '') || entry.title || 'Playlist / Canción';
    }
    meta.appendChild(titleEl);

    const badges = document.createElement('div');
    badges.className = 'preview-badges';
    if (entry && !entry.loading && !entry.error) {
      const typeBadge = document.createElement('span');
      typeBadge.className = 'badge badge-accent';
      typeBadge.textContent = entry.is_playlist ? 'Playlist' : 'Canción';
      badges.appendChild(typeBadge);

      const count = Number(entry.track_count || 1);
      const countBadge = document.createElement('span');
      countBadge.className = 'badge';
      countBadge.textContent = count === 1 ? '1 pista' : `${count} pistas`;
      badges.appendChild(countBadge);
    }
    meta.appendChild(badges);
    card.appendChild(meta);

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn-secondary btn-xs multi-preview-remove-btn';
    removeBtn.textContent = 'Quitar';
    removeBtn.setAttribute('aria-label', 'Quitar URL de la lista');
    removeBtn.addEventListener('click', () => {
      multiPreviewMap.delete(url);
      const remaining = parseInputUrls(urlInput.value).filter((u) => u !== url);
      urlInput.value = remaining.join('\n');
      handleUrlsChanged(remaining);
    });
    card.appendChild(removeBtn);

    multiPreviewList.appendChild(card);
  });
}

async function fetchMultiPreviews(urls) {
  renderMultiPreviewCards(urls);
  const { format } = parseFormatQuality();
  await Promise.all(
    urls.map(async (url) => {
      if (!/^https?:\/\//i.test(url)) return;
      const existing = multiPreviewMap.get(url);
      if (existing && !existing.loading && !existing.error) return;
      multiPreviewMap.set(url, { loading: true });
      renderMultiPreviewCards(parseInputUrls(urlInput.value));
      try {
        const res = await fetch(`/api/preview?_t=${Date.now()}`, {
          method: 'POST',
          cache: 'no-store',
          headers: {
            'Content-Type': 'application/json',
            'Cache-Control': 'no-cache',
            'X-CSRF-Token': csrfToken,
          },
          body: JSON.stringify({ url, format }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          multiPreviewMap.set(url, { error: err.error || 'Error al cargar vista previa' });
        } else {
          const data = await res.json();
          multiPreviewMap.set(url, data);
        }
      } catch (_) {
        multiPreviewMap.set(url, { error: 'Sin conexión al obtener vista previa' });
      }
      renderMultiPreviewCards(parseInputUrls(urlInput.value));
    })
  );
}

function handleUrlsChanged(urls, options = {}) {
  if (urls.length > 1) {
    currentPreview = null;
    fetchMultiPreviews(urls);
  } else {
    if (multiPreviewList) {
      multiPreviewList.hidden = true;
      multiPreviewList.replaceChildren();
    }
    fetchPreview(urls[0] || '', options);
  }
}

async function init() {
  renderRecentDirChips();
  renderHistory();

  if (backendStatusEl) {
    backendStatusEl.addEventListener('click', () => {
      setBackendStatus('checking', 'Comprobando...');
      checkBackendHealth({ showErrorOnFail: true });
    });
  }

  await checkBackendHealth({ showErrorOnFail: true });
  if (healthTimer) clearInterval(healthTimer);
  healthTimer = setInterval(() => {
    checkBackendHealth();
  }, 30000);

  try {
    const res = await fetch('/api/default-dir');
    if (res.ok) {
      const data = await res.json();
      if (data.default_dir) {
        destInput.value = data.default_dir;
        if (loadRecentDirs().length === 0) saveRecentDir(data.default_dir);
      }
    }
  } catch (_) {}

  try {
    const currentDirs = loadRecentDirs();
    if (currentDirs.length > 0) {
      const valRes = await fetch('/api/validate-dirs', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify({ paths: currentDirs }),
      });
      if (valRes.ok) {
        const valData = await valRes.json();
        if (Array.isArray(valData.valid)) {
          localStorage.setItem(RECENT_DIRS_KEY, JSON.stringify(valData.valid.slice(0, 5)));
          renderRecentDirChips();
        }
      }
    }
  } catch (_) {}

  loadLibrary();

  try {
    const jobsRes = await fetch('/api/jobs');
    if (jobsRes.ok) {
      const jobsData = await jobsRes.json();
      const serverJobs = Array.isArray(jobsData.jobs) ? jobsData.jobs : [];
      if (serverJobs.length > 0) {
        const localItems = loadHistory();
        const existingJobIds = new Set(localItems.map((it) => it.job_id).filter(Boolean));
        for (const job of serverJobs) {
          if (existingJobIds.has(job.job_id)) continue;
          const promoted = Array.isArray(job.promoted_files) ? job.promoted_files : [];
          if (job.status === 'completed' && promoted.length > 0) {
            const tracks = (job.manifest && job.manifest.tracks) || [];
            promoted.forEach((filePath, idx) => {
              const fileName = String(filePath).split(/[\\/]/).pop() || `Pista ${idx + 1}`;
              const cleanTitle = fileName.replace(/\.[^.]+$/, '');
              const trackMeta = tracks[idx];
              localItems.push({
                id: `${job.job_id}-${idx}`,
                job_id: job.job_id,
                status: 'completed',
                title: (trackMeta && trackMeta.title) || cleanTitle,
                track_number: parseTrackNumber(fileName, idx),
                format: job.audio_format || 'mp3',
                quality: job.quality || '192',
                audio_url: `/api/jobs/${job.job_id}/audio/${idx}`,
              });
            });
          } else {
            localItems.push({
              id: job.job_id,
              job_id: job.job_id,
              url: job.url,
              dest_dir: job.dest_dir,
              format: job.audio_format || 'mp3',
              quality: job.quality || '192',
              title: job.url,
              status: job.status,
              summary: job.error || '',
            });
          }
        }
        saveHistory(localItems);
        renderHistory();
      }
    }
  } catch (_) {}
}

function stopStreams() {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function finalizeHistoryFromJob(jobId, data) {
  let jobDetails = null;
  try {
    const resp = await fetch(`/api/jobs/${jobId}`);
    if (resp.ok) jobDetails = await resp.json();
  } catch (_) {}

  const promoted = (jobDetails && jobDetails.promoted_files) || data.promoted_files || [];
  const manifest = (jobDetails && jobDetails.manifest) || data.manifest;
  const tracks = (manifest && manifest.tracks) || [];
  const { format: selectedFormat, quality: selectedQuality } = parseFormatQuality();
  const format = (jobDetails && jobDetails.audio_format) || selectedFormat;
  const quality = (jobDetails && jobDetails.quality) || selectedQuality;
  const author = (currentJobMeta && currentJobMeta.author) || '';
  const playlistTitle = (currentJobMeta && currentJobMeta.playlist_title) || '';
  const thumb = data.thumbnail_url || (currentJobMeta && currentJobMeta.thumbnail_url) || '';

  if (manifest) {
    finalizeLiveQueueFromManifest(manifest, currentJobMeta && currentJobMeta.requestPayload);
  }

  if (data.status === 'completed' && promoted.length > 0) {
    if (downloadZipBtn) {
      downloadZipBtn.href = `/api/jobs/${jobId}/zip?include_m3u=1`;
      downloadZipBtn.hidden = false;
    }
    const items = loadHistory().filter((it) => it.job_id !== jobId);
    promoted.forEach((filePath, idx) => {
      const fileName = String(filePath).split(/[\\/]/).pop() || `Pista ${idx + 1}`;
      const cleanTitle = fileName.replace(/\.[^.]+$/, '');
      const trackMeta = tracks[idx];
      items.unshift({
        id: `${jobId}-${idx}`,
        job_id: jobId,
        status: 'completed',
        title: (trackMeta && trackMeta.title) || cleanTitle,
        track_number: parseTrackNumber(fileName, idx),
        author,
        playlist_title: playlistTitle,
        format,
        quality,
        thumbnail_url: thumb,
        audio_url: `/api/jobs/${jobId}/audio/${idx}`,
      });
    });
    saveHistory(items);
    renderHistory();
    return;
  }

  upsertHistory({
    id: jobId,
    job_id: jobId,
    status: data.status,
    title: data.current_track || (currentJobMeta && currentJobMeta.title) || undefined,
    author,
    playlist_title: playlistTitle,
    format,
    quality,
    thumbnail_url: thumb,
    summary: summaryEl.textContent,
  });
}

function renderQueuedPlaylists() {
  if (!queuedPlaylistsList) return;
  queuedPlaylistsList.replaceChildren();
  for (const item of queuedPlaylistsState) {
    const li = document.createElement('li');
    li.className = 'queued-playlist-item';

    const titleSpan = document.createElement('span');
    titleSpan.className = 'queued-playlist-title';
    titleSpan.textContent = item.title || 'Playlist en cola';
    li.appendChild(titleSpan);

    const statusBadge = document.createElement('span');
    statusBadge.className = `badge ${item.status || 'pending'}`;
    if (item.totalTracks > 0) {
      statusBadge.textContent = `${item.doneTracks} / ${item.totalTracks} pistas`;
    } else {
      statusBadge.textContent = item.status === 'pending' ? 'En cola' : (item.status || 'En cola');
    }
    li.appendChild(statusBadge);
    queuedPlaylistsList.appendChild(li);
  }
}

function applySnapshot(data) {
  progressCard.classList.add('visible');
  const activeFormat = (currentJobMeta && currentJobMeta.requestPayload && currentJobMeta.requestPayload.format) || parseFormatQuality().format;
  updateProcessingEngineBadge(activeFormat);
  const status = String(data.status || 'pending').toLowerCase();
  jobStatus.textContent = status;
  jobStatus.className = `badge ${status}`;
  if (trackLatencyBadge) {
    const eh = lastTelemetryData && lastTelemetryData.engine_health;
    const latState = String(data.latency_state || 'HEALTHY').toUpperCase();
    let latLabel = data.latency_label || '';
    if (!latLabel) {
      if (latState === 'SLOW') {
        latLabel = 'Lento / Throttling';
      } else if (latState === 'STALLED' || latState === 'ERROR') {
        latLabel = eh && eh.state !== 'STALLED' ? (eh.label || 'Normal') : 'Atascado · Reintentando';
      } else {
        latLabel = 'Normal';
      }
    }
    trackLatencyBadge.textContent = latLabel;
    trackLatencyBadge.className = `badge badge-latency is-${latState.toLowerCase()}`;
  }
  if (lastTelemetryData && Array.isArray(lastTelemetryData.workers)) {
    renderWorkerActivityLine(lastTelemetryData.workers);
  }
  const pct = Math.max(0, Math.min(100, Math.round(Number(data.progress || 0))));
  animateProgressBar(pct);
  if (progressPercent) progressPercent.textContent = `${pct}%`;
  progressMsg.textContent = data.message || '';
  if (status === 'completed' || pct >= 100) {
    trackTitle.textContent = 'Descarga completada';
  } else if (data.current_track) {
    trackTitle.textContent = data.current_track;
  }
  if (data.current_track) {
    updateLiveQueueForProgress(data.current_track, data);
  }
  if (data.thumbnail_url) {
    setImageSource(trackThumb, data.thumbnail_url);
    trackThumb.style.display = 'block';
  } else if (!trackThumb.getAttribute('src')) {
    setImageSource(trackThumb, '');
  }

  const activeJobId = data.job_id || currentJobId;
  if (activeJobId && queuedPlaylistsState.length > 0) {
    const qItem = queuedPlaylistsState.find((q) => q.jobId === activeJobId);
    if (qItem) {
      qItem.status = status;
      const done = Number(data.current_index || data.downloaded_count || qItem.doneTracks || 0);
      const total = Number(data.total_tracks || qItem.totalTracks || 0);
      qItem.doneTracks = total > 0 ? Math.min(done, total) : done;
      if (total > 0) qItem.totalTracks = total;
      if (status === 'completed' && qItem.totalTracks > 0) {
        qItem.doneTracks = qItem.totalTracks;
      }
      renderQueuedPlaylists();
    }
  }

  const terminal = ['completed', 'failed', 'cancelled'].includes(status);
  if (retryBtn && !terminal) {
    retryBtn.hidden = true;
  }
  if (terminal) {
    stopStreams();
    cancelBtn.disabled = true;
    submitBtn.disabled = false;
    let summaryText = '';
    if (status === 'completed') {
      const dl = data.downloaded_count ?? (data.manifest ? data.manifest.downloaded.length : 0);
      const sk = data.skipped_count ?? (data.manifest ? data.manifest.skipped_archive.length : 0);
      const fl = data.failed_count ?? (data.manifest ? data.manifest.failed.length : 0);
      summaryText = `Descargadas: ${dl} | Ya existían: ${sk} | En cuarentena: ${fl}`;
    } else if (status === 'failed') {
      summaryText = `Error: ${data.error || data.message || 'Fallo en la descarga'}`;
      if (queueTracksState.length > 0 && currentJobMeta) {
        const shortErr = String(data.error || data.message || 'Fallo en la descarga').trim().slice(0, 60);
        queueTracksState = queueTracksState.map((item) => ({
          ...item,
          status: 'failed',
          label: `Error: ${shortErr}`,
          badgeClass: 'failed',
          retryPayload: currentJobMeta.requestPayload,
        }));
        renderLiveTrackQueue();
      }
    } else {
      summaryText = 'Descarga cancelada.';
    }
    summaryEl.textContent = summaryText;

    if (retryBtn) {
      retryBtn.hidden = !['failed', 'cancelled'].includes(status);
    }

    if (currentJobId) {
      const finishedJobId = currentJobId;
      lastFinishedJobId = finishedJobId;
      currentJobId = null;
      finalizeHistoryFromJob(finishedJobId, data);
    }
  }
}

let progressAnimFrame = null;
let progressTargetValue = 0;

function animateProgressBar(targetPct) {
  if (!progressBar) return;
  progressTargetValue = targetPct;
  if (targetPct === 0 || targetPct === 100) {
    if (progressAnimFrame !== null) {
      cancelAnimationFrame(progressAnimFrame);
      progressAnimFrame = null;
    }
    progressBar.value = targetPct;
    return;
  }
  if (progressAnimFrame !== null) return;
  const step = () => {
    const current = Number(progressBar.value || 0);
    const diff = progressTargetValue - current;
    if (Math.abs(diff) < 0.35) {
      progressBar.value = progressTargetValue;
      progressAnimFrame = null;
      return;
    }
    progressBar.value = current + diff * 0.3;
    progressAnimFrame = requestAnimationFrame(step);
  };
  progressAnimFrame = requestAnimationFrame(step);
}

let pendingSseSnapshot = null;
let sseRafId = null;

function scheduleSseSnapshot(snapshot) {
  pendingSseSnapshot = snapshot;
  if (sseRafId !== null) return;
  sseRafId = requestAnimationFrame(() => {
    sseRafId = null;
    if (pendingSseSnapshot) {
      const next = pendingSseSnapshot;
      pendingSseSnapshot = null;
      applySnapshot(next);
    }
  });
}

function startMonitoring(jobId) {
  stopStreams();
  currentJobId = jobId;
  lastFinishedJobId = jobId;
  cancelBtn.disabled = false;
  summaryEl.textContent = '';
  if (retryBtn) retryBtn.hidden = true;
  if (downloadZipBtn) {
    downloadZipBtn.hidden = true;
    downloadZipBtn.href = '#';
  }

  eventSource = new EventSource(`/api/jobs/${jobId}/events`);
  const handleEvent = (ev) => {
    try {
      const parsed = JSON.parse(ev.data);
      const isTerminal = ['completed', 'failed', 'cancelled'].includes(
        String(parsed.status || '').toLowerCase()
      );
      if (isTerminal || ev.type !== 'progress') {
        if (sseRafId !== null) {
          cancelAnimationFrame(sseRafId);
          sseRafId = null;
          pendingSseSnapshot = null;
        }
        applySnapshot(parsed);
      } else {
        scheduleSseSnapshot(parsed);
      }
    } catch (_) {}
  };
  ['snapshot', 'status', 'progress', 'completed', 'failed', 'cancelled'].forEach((name) => {
    eventSource.addEventListener(name, handleEvent);
  });

  pollErrorCount = 0;
  pollTimer = setInterval(async () => {
    try {
      const r = await fetch(`/api/jobs/${jobId}`);
      if (r.ok) {
        pollErrorCount = 0;
        const job = await r.json();
        if (job.progress) applySnapshot(job.progress);
      } else {
        pollErrorCount += 1;
      }
    } catch (_) {
      pollErrorCount += 1;
      if (pollErrorCount >= 3) {
        setBackendStatus('offline', 'Sin conexión');
        showFormError('Se perdió la conexión con el servidor local durante la descarga.', {
          onRetry: () => checkBackendHealth({ showErrorOnFail: true }),
        });
      }
    }
  }, 1500);
}

async function retryJob(jobId) {
  if (!jobId) return;
  clearFormError();
  try {
    const res = await fetch(`/api/jobs/${jobId}/retry`, {
      method: 'POST',
      headers: {
        'X-CSRF-Token': csrfToken,
      },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showFormError(data.error || 'No se pudo reintentar la descarga.');
      return;
    }
    submitBtn.disabled = true;
    startMonitoring(data.job_id);
  } catch (_) {
    showFormError('Error de conexión al intentar reintentar la descarga.');
  }
}

if (retryBtn) {
  retryBtn.addEventListener('click', () => {
    if (lastFinishedJobId) {
      retryJob(lastFinishedJobId);
    }
  });
}

function parseInputUrls(raw) {
  return String(raw || '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

async function submitDownloadJob(requestPayload, { monitor = true } = {}) {
  clearFormError();
  if (form) form.setAttribute('aria-busy', 'true');
  setButtonLoading(submitBtn, true, 'Iniciando...');

  try {
    const res = await fetch('/api/jobs', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrfToken,
      },
      body: JSON.stringify(requestPayload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      setButtonLoading(submitBtn, false);
      if (form) form.removeAttribute('aria-busy');
      showFormError(data.error || 'Error al crear el trabajo.', {
        onRetry: () => submitDownloadJob(requestPayload, { monitor }),
      });
      return false;
    }

    setButtonLoading(submitBtn, false);
    submitBtn.disabled = false;
    if (form) form.removeAttribute('aria-busy');
    setBackendStatus('online', 'Conectado');

    saveRecentDir(requestPayload.dest_dir);

    const previewTracks = (currentPreview && currentPreview.tracks) || [];
    const selectedSet = Array.isArray(requestPayload.selected_tracks)
      ? new Set(requestPayload.selected_tracks)
      : null;

    if (monitor) {
      if (previewTracks.length > 0 && requestPayload.tracks) {
        queueTracksState = previewTracks
          .filter((t) => !selectedSet || selectedSet.has(t.index))
          .map((t) => ({
            id: t.id || '',
            index: t.index,
            url: t.url || (t.id ? `https://www.youtube.com/watch?v=${t.id}` : ''),
            title: `${String(t.index).padStart(2, '0')} - ${t.title}`,
            rawTitle: t.title,
            status: 'queued',
            label: 'En cola',
            badgeClass: '',
          }));
      } else {
        queueTracksState = [
          {
            id: '',
            url: requestPayload.url,
            title: (currentPreview && currentPreview.title) || requestPayload.url,
            rawTitle: (currentPreview && currentPreview.title) || requestPayload.url,
            status: 'queued',
            label: 'En cola',
            badgeClass: '',
          },
        ];
      }
      renderLiveTrackQueue();

      currentJobMeta = {
        title: (currentPreview && currentPreview.title) || requestPayload.url,
        author: (currentPreview && currentPreview.author) || '',
        playlist_title: (currentPreview && currentPreview.is_playlist) ? currentPreview.title : '',
        thumbnail_url: (currentPreview && (currentPreview.thumbnail || currentPreview.thumbnail_url)) || '',
        requestPayload,
      };
    }

    const realTitle =
      requestPayload.playlist_title ||
      (monitor && currentJobMeta && currentJobMeta.title) ||
      (currentPreview && currentPreview.title) ||
      'Descarga en cola';
    const totalTrackCount = Array.isArray(requestPayload.tracks) && requestPayload.tracks.length > 0
      ? requestPayload.tracks.length
      : (Array.isArray(requestPayload.selected_tracks) ? requestPayload.selected_tracks.length : 0);
    const existingPlIdx = queuedPlaylistsState.findIndex(
      (q) =>
        q.jobId === data.job_id ||
        (requestPayload.url && q.url === requestPayload.url) ||
        (realTitle && realTitle !== 'Descarga en cola' && q.title === realTitle)
    );
    if (existingPlIdx >= 0) {
      const prevPl = queuedPlaylistsState[existingPlIdx];
      queuedPlaylistsState[existingPlIdx] = {
        ...prevPl,
        jobId: data.job_id,
        url: requestPayload.url || prevPl.url || '',
        title: realTitle,
        totalTracks: totalTrackCount > 0 ? totalTrackCount : prevPl.totalTracks,
        status: data.status || 'pending',
      };
    } else {
      queuedPlaylistsState.push({
        jobId: data.job_id,
        url: requestPayload.url || '',
        title: realTitle,
        doneTracks: 0,
        totalTracks: totalTrackCount,
        status: data.status || 'pending',
      });
    }
    renderQueuedPlaylists();

    upsertHistory({
      id: data.job_id,
      job_id: data.job_id,
      url: requestPayload.url,
      dest_dir: requestPayload.dest_dir,
      format: requestPayload.format,
      quality: requestPayload.quality,
      title: realTitle,
      author: (monitor && currentJobMeta && currentJobMeta.author) || '',
      playlist_title: requestPayload.playlist_title || (monitor && currentJobMeta && currentJobMeta.playlist_title) || '',
      thumbnail_url: requestPayload.thumbnail_url || (monitor && currentJobMeta && currentJobMeta.thumbnail_url) || '',
      status: data.status || 'pending',
    });
    if (requestPayload.playlist_title) {
      const plName = String(requestPayload.playlist_title).trim();
      const existingIdx = libraryPlaylists.findIndex(
        (p) => p && (p.name === plName || p.folder === plName || (p.url && p.url === requestPayload.url))
      );
      if (existingIdx >= 0) {
        const existing = libraryPlaylists[existingIdx];
        if (totalTrackCount > 0 && Number(existing.expected_count || 0) < totalTrackCount) {
          existing.expected_count = totalTrackCount;
        }
        if (requestPayload.thumbnail_url && !existing.thumbnail_url) {
          existing.thumbnail_url = requestPayload.thumbnail_url;
        }
      } else {
        libraryPlaylists.unshift({
          name: plName,
          folder: plName,
          downloaded_count: 0,
          expected_count: totalTrackCount,
          missing_count: totalTrackCount,
          url: requestPayload.url,
          thumbnail_url: requestPayload.thumbnail_url || '',
          tracks: [],
        });
      }
      renderLibraryPlaylists();
    }
    if (monitor) {
      startMonitoring(data.job_id);
    }
    loadLibrary();
    return true;
  } catch (_) {
    setButtonLoading(submitBtn, false);
    if (form) form.removeAttribute('aria-busy');
    setBackendStatus('offline', 'Sin conexión');
    showFormError('Error de conexión con el servidor local.', {
      onRetry: () => submitDownloadJob(requestPayload, { monitor }),
    });
    return false;
  }
}

if (pasteBtn) {
  pasteBtn.addEventListener('click', async () => {
    clearFormError();
    try {
      const text = await navigator.clipboard.readText();
      if (text && text.trim()) {
        urlInput.value = text.trim();
        const urls = parseInputUrls(urlInput.value);
        if (urls.length > 0) {
          handleUrlsChanged(urls);
        }
      }
    } catch (_) {
      urlInput.focus();
      showFormError('No se pudo leer el portapapeles; pega la URL manualmente.');
    }
  });
}

const originalButtonNodes = new WeakMap();

function setButtonLoading(btn, isLoading, loadingText) {
  if (!btn) return;
  if (isLoading) {
    if (!originalButtonNodes.has(btn)) {
      originalButtonNodes.set(btn, Array.from(btn.childNodes));
    }
    const spinner = document.createElement('span');
    spinner.className = 'spinner spinner-sm';
    spinner.setAttribute('aria-hidden', 'true');
    const label = document.createElement('span');
    label.textContent = loadingText;
    btn.replaceChildren(spinner, label);
    btn.disabled = true;
    btn.classList.add('is-loading');
    btn.setAttribute('aria-busy', 'true');
  } else {
    btn.disabled = false;
    btn.classList.remove('is-loading');
    btn.setAttribute('aria-busy', 'false');
    const saved = originalButtonNodes.get(btn);
    if (saved) {
      btn.replaceChildren(...saved);
    }
  }
}

if (pickFolderBtn) {
  pickFolderBtn.addEventListener('click', async () => {
    clearFormError();
    setButtonLoading(pickFolderBtn, true, 'Abriendo...');
    try {
      const res = await fetch('/api/pick-folder', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify({ initial_dir: destInput.value.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.selected_dir) {
        destInput.value = data.selected_dir;
        saveRecentDir(data.selected_dir);
      } else if (!res.ok) {
        showFormError(data.error || 'Selector de carpetas no disponible.');
      }
    } catch (_) {
      showFormError('No se pudo abrir el selector de carpetas.', {
        onRetry: () => pickFolderBtn.click(),
      });
    } finally {
      setButtonLoading(pickFolderBtn, false);
    }
  });
}

if (formatQualitySelect) {
  formatQualitySelect.addEventListener('change', updateFfmpegWarning);
}

if (destInput) {
  destInput.addEventListener('change', () => {
    checkBackendHealth();
    loadLibrary();
  });
}

let libraryItems = [];

function switchViewTab(view) {
  const isDownloader = view === 'downloader';
  const isLibrary = view === 'library';
  const isTelemetry = view === 'telemetry';
  if (tabDownloader) {
    tabDownloader.classList.toggle('is-active', isDownloader);
    tabDownloader.setAttribute('aria-selected', String(isDownloader));
  }
  if (tabLibrary) {
    tabLibrary.classList.toggle('is-active', isLibrary);
    tabLibrary.setAttribute('aria-selected', String(isLibrary));
  }
  if (tabTelemetry) {
    tabTelemetry.classList.toggle('is-active', isTelemetry);
    tabTelemetry.setAttribute('aria-selected', String(isTelemetry));
  }
  if (downloaderWorkspace) downloaderWorkspace.hidden = !isDownloader;
  if (downloaderPanel) downloaderPanel.hidden = !isDownloader;
  if (historyCard) historyCard.hidden = !isDownloader;
  if (progressCard && !isDownloader) {
    progressCard.dataset.wasVisible = progressCard.classList.contains('visible') ? '1' : '';
    progressCard.hidden = true;
  } else if (progressCard && isDownloader) {
    progressCard.hidden = false;
  }
  if (libraryCard) libraryCard.hidden = !isLibrary;
  if (telemetryCard) telemetryCard.hidden = !isTelemetry;
  if (isLibrary) {
    loadLibrary();
  } else if (isTelemetry) {
    loadTelemetry();
    loadDiagnostics();
  }
}

function renderLibrary() {
  if (!libraryList) return;
  const q = (librarySearch ? librarySearch.value : '').trim().toLowerCase();
  const fmt = (libraryFormatFilter ? libraryFormatFilter.value : '').trim().toLowerCase();
  const filtered = libraryItems.filter((item) => {
    const matchesText =
      !q ||
      String(item.name || '').toLowerCase().includes(q) ||
      String(item.folder || '').toLowerCase().includes(q) ||
      String(item.relative_path || '').toLowerCase().includes(q);
    const matchesFmt = !fmt || String(item.format || '').toLowerCase() === fmt;
    return matchesText && matchesFmt;
  });

  libraryList.replaceChildren();
  if (filtered.length === 0) {
    const empty = document.createElement('li');
    empty.className = 'sub';
    empty.textContent =
      libraryItems.length === 0
        ? 'No hay archivos de audio en esta carpeta todavía.'
        : 'No hay archivos que coincidan con el filtro.';
    libraryList.appendChild(empty);
    return;
  }

  const destVal = destInput ? destInput.value.trim() : '';
  const mappedQueue = filtered.map((item) => {
    const params = new URLSearchParams({ path: item.relative_path || item.path || item.name });
    if (destVal) params.set('dest_dir', destVal);
    return {
      title: item.title || item.name,
      author: item.folder || (item.format ? item.format.toUpperCase() : 'Audio local'),
      playlist_title: item.folder || '',
      thumbnail_url: '',
      audio_url: `/api/library/audio?${params.toString()}`,
    };
  });

  filtered.forEach((item, idx) => {
    const li = document.createElement('li');
    li.className = 'library-item';

    const meta = document.createElement('div');
    meta.className = 'library-item-meta';

    const title = document.createElement('strong');
    title.className = 'library-item-title';
    title.textContent = item.title || item.name;
    meta.appendChild(title);

    const sub = document.createElement('span');
    sub.className = 'sub';
    const sizeKb = item.size ? `${Math.max(1, Math.round(item.size / 1024))} KB` : '';
    const parts = [
      item.folder || 'Raíz',
      item.format ? item.format.toUpperCase() : '',
      sizeKb,
    ].filter(Boolean);
    sub.textContent = parts.join(' · ');
    meta.appendChild(sub);

    const actions = document.createElement('div');
    actions.className = 'library-item-actions';

    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.textContent = (item.format || 'audio').toUpperCase();
    actions.appendChild(badge);

    const playBtn = document.createElement('button');
    playBtn.type = 'button';
    playBtn.className = 'btn-secondary btn-xs';
    playBtn.textContent = 'Reproducir';
    playBtn.addEventListener('click', () => {
      playableQueue = mappedQueue;
      playTrackAtIndex(idx);
    });
    actions.appendChild(playBtn);

    li.appendChild(meta);
    li.appendChild(actions);
    libraryList.appendChild(li);
  });
}

function renderLibraryPlaylists() {
  if (!libraryPlaylistsGrid) return;
  libraryPlaylistsGrid.replaceChildren();
  if (!Array.isArray(libraryPlaylists) || libraryPlaylists.length === 0) {
    return;
  }

  const destVal = destInput ? destInput.value.trim() : '';

  for (const pl of libraryPlaylists) {
    const card = document.createElement('div');
    card.className = 'library-playlist-card';

    const cover = document.createElement('img');
    cover.className = 'library-playlist-cover';
    cover.alt = pl.name || 'Playlist';
    attachCoverErrorHandler(cover);
    setImageSource(cover, pl.thumbnail_url || '');
    card.appendChild(cover);

    const body = document.createElement('div');
    body.className = 'library-playlist-body';

    const title = document.createElement('strong');
    title.className = 'library-playlist-title';
    title.textContent = pl.name || 'Playlist';
    body.appendChild(title);

    const countRow = document.createElement('div');
    countRow.className = 'library-playlist-counts';
    const dlCount = Number(pl.downloaded_count || 0);
    const expCount = Number(pl.expected_count || dlCount);
    const countSpan = document.createElement('span');
    countSpan.className = 'sub';
    countSpan.textContent = `${dlCount} / ${expCount} pistas`;
    countRow.appendChild(countSpan);

    const missingCount = Number(pl.missing_count || (Array.isArray(pl.missing) ? pl.missing.length : 0));
    if (missingCount > 0) {
      const missBadge = document.createElement('span');
      missBadge.className = 'badge badge-warning';
      missBadge.textContent = `${missingCount} faltantes`;
      countRow.appendChild(missBadge);
    }
    body.appendChild(countRow);

    const actions = document.createElement('div');
    actions.className = 'library-playlist-actions';

    const playPlBtn = document.createElement('button');
    playPlBtn.type = 'button';
    playPlBtn.className = 'btn-secondary btn-xs';
    playPlBtn.textContent = 'Reproducir lista';
    playPlBtn.disabled = !Array.isArray(pl.tracks) || pl.tracks.length === 0;
    playPlBtn.addEventListener('click', () => {
      if (!Array.isArray(pl.tracks) || pl.tracks.length === 0) return;
      playableQueue = pl.tracks.map((item) => {
        const params = new URLSearchParams({ path: item.relative_path || item.path || item.name });
        if (destVal) params.set('dest_dir', destVal);
        return {
          title: item.title || item.name,
          author: pl.name || 'Playlist',
          playlist_title: pl.name || '',
          thumbnail_url: pl.thumbnail_url || '',
          audio_url: `/api/library/audio?${params.toString()}`,
        };
      });
      playTrackAtIndex(0);
    });
    actions.appendChild(playPlBtn);

    if (pl.url || missingCount > 0) {
      const fillBtn = document.createElement('button');
      fillBtn.type = 'button';
      fillBtn.className = 'primary btn-xs';
      fillBtn.textContent = 'Completar faltantes';
      fillBtn.addEventListener('click', async () => {
        setButtonLoading(fillBtn, true, 'Revisando...');
        const { format, quality } = parseFormatQuality();
        try {
          const res = await fetch('/api/library/sync-playlist', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'X-CSRF-Token': csrfToken,
            },
            body: JSON.stringify({
              folder: pl.folder || pl.name,
              url: pl.url || '',
              dest_dir: destVal,
              format,
              quality,
            }),
          });
          const data = await res.json().catch(() => ({}));
          if (res.ok && data.job_id) {
            switchViewTab('downloader');
            startMonitoring(data.job_id);
          } else if (res.ok && data.status === 'up_to_date') {
            fillBtn.textContent = 'Al día ✓';
            setTimeout(() => loadLibrary(), 1200);
          } else {
            showFormError(data.error || 'No se pudieron completar las pistas faltantes.');
          }
        } catch (_) {
          showFormError('Error de conexión al sincronizar la playlist.');
        } finally {
          setButtonLoading(fillBtn, false);
        }
      });
      actions.appendChild(fillBtn);
    }

    body.appendChild(actions);
    card.appendChild(body);
    libraryPlaylistsGrid.appendChild(card);
  }
}

async function loadLibrary() {
  if (!libraryList) return;
  const destVal = destInput ? destInput.value.trim() : '';
  const url = destVal
    ? `/api/library?dest_dir=${encodeURIComponent(destVal)}`
    : '/api/library';
  try {
    const res = await fetch(url);
    if (!res.ok) return;
    const data = await res.json();
    libraryItems = Array.isArray(data.tracks) ? data.tracks : [];
    libraryPlaylists = Array.isArray(data.playlists) ? data.playlists : [];
    if (libraryCountBadge) {
      libraryCountBadge.textContent = String(libraryItems.length);
    }
    if (libraryDirLabel && data.directory) {
      libraryDirLabel.textContent = data.directory;
    }
    renderLibraryPlaylists();
    renderLibraryQueue(Array.isArray(data.queue_items) ? data.queue_items : []);
    renderLibrary();
  } catch (_) {}
}

let libraryQueueExpanded = false;

if (libraryQueueToggleBtn) {
  libraryQueueToggleBtn.addEventListener('click', () => {
    libraryQueueExpanded = !libraryQueueExpanded;
    if (libraryQueueList) libraryQueueList.hidden = !libraryQueueExpanded;
    libraryQueueToggleBtn.textContent = libraryQueueExpanded ? 'Ocultar' : 'Mostrar';
    libraryQueueToggleBtn.setAttribute('aria-expanded', String(libraryQueueExpanded));
  });
}

function renderLibraryQueue(_queueItems) {
  if (!libraryQueueSection || !libraryQueueList) return;
  libraryQueueList.replaceChildren();
  libraryQueueSection.hidden = true;
}

let lastTelemetryData = null;
let lastDiagnosticsData = null;

function formatBytesGB(bytes) {
  const num = Number(bytes || 0);
  if (!Number.isFinite(num) || num <= 0) return '0 GB';
  return `${(num / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function updateEngineHealthPill(telemetry) {
  if (!engineHealthPill || !telemetry) return;
  const eh = telemetry.engine_health || {};
  const cb = telemetry.circuit_breaker || {};
  const state = String(eh.state || 'HEALTHY').toUpperCase();
  let cls = 'is-healthy';
  let label = eh.label || 'Normal';
  if (state === 'COOLDOWN' || cb.state === 'OPEN') {
    cls = 'is-slow';
    const rem = Math.max(0, Math.round(Number(cb.cooldown_remaining_s || cb.cooldown_seconds || 0)));
    label = eh.label || `Enfriamiento YouTube · ${rem}s`;
  } else if (state === 'SLOW') {
    cls = 'is-slow';
    label = eh.label || 'Lento / Throttling';
  } else if (state === 'STALLED' || state === 'ERROR') {
    cls = 'is-stalled';
    label = eh.label || 'Atascado · Reintentando';
  }
  engineHealthPill.className = `status-pill engine-health-pill ${cls}`;
  if (engineHealthLabel) engineHealthLabel.textContent = label;
  const avgS = Number(eh.avg_track_s || (Number(telemetry.avg_track_ms || 0) / 1000)).toFixed(1);
  const tpm = Number(eh.tracks_per_min ?? telemetry.tracks_per_min ?? 0).toFixed(1);
  const eta = Number(eh.eta_seconds ?? telemetry.eta_seconds ?? 0);
  const etaStr = eta > 0 ? `${Math.round(eta)}s` : '--';
  if (engineHealthMetrics) {
    engineHealthMetrics.textContent = `${avgS} s/pista · ${tpm} pistas/min · ETA ${etaStr}`;
  }
}

async function loadTelemetry() {
  try {
    const res = await fetch('/api/telemetry');
    if (res.status === 503) {
      if (engineHealthPill) {
        engineHealthPill.dataset.state = 'degraded';
        engineHealthPill.textContent = 'Telemetría en espera';
      }
      return;
    }
    if (!res.ok) return;
    const data = await res.json();
    lastTelemetryData = data;
    isQueuePaused = Boolean(data.paused);
    updateEngineHealthPill(data);

    if (activeDownloadsBadge) {
      const totalActive = Number(data.pending_count || 0) + Number(data.active_downloads || 0);
      activeDownloadsBadge.textContent = String(totalActive);
      activeDownloadsBadge.hidden = totalActive <= 0;
    }

    if (kpiAvgTrack) {
      kpiAvgTrack.textContent = formatDurationXmYs(data.avg_track_ms || 0);
    }
    if (kpiBreakdown) {
      const netMs = Math.round(Number(data.avg_extract_ms || 0) + Number(data.avg_download_ms || 0));
      const ffMs = Math.round(Number(data.avg_ffmpeg_ms || 0));
      kpiBreakdown.textContent = `${formatDurationXmYs(netMs)} / ${formatDurationXmYs(ffMs)}`;
    }
    if (kpiTpm) {
      kpiTpm.textContent = `${Number(data.tracks_per_min || 0).toFixed(1)} pistas/min`;
    }
    if (kpiSuccessRate) {
      kpiSuccessRate.textContent = `${Number(data.success_rate ?? 100).toFixed(1)}%`;
    }
    if (kpiQuarantine) {
      kpiQuarantine.textContent = String(data.quarantine_count ?? 0);
    }
    if (retryQuarantineBtn) {
      retryQuarantineBtn.disabled = Number(data.quarantine_count ?? 0) === 0;
    }
    if (kpiCircuitBreaker) {
      const cb = data.circuit_breaker || {};
      const cd = Number(cb.cooldown_remaining_s || 0);
      kpiCircuitBreaker.textContent = cd > 0 ? `${cb.state || 'OPEN'} (${cd}s)` : String(cb.state || 'CLOSED');
    }

    if (failureCausesBody) {
      const causes = Array.isArray(data.failure_causes) ? data.failure_causes : [];
      failureCausesBody.replaceChildren();
      if (causes.length === 0) {
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 3;
        td.className = 'sub';
        td.textContent = 'Sin fallas registradas';
        tr.appendChild(td);
        failureCausesBody.appendChild(tr);
      } else {
        for (const c of causes) {
          const tr = document.createElement('tr');
          const tdCat = document.createElement('td');
          tdCat.textContent = String(c.category || 'UNKNOWN');
          const tdCount = document.createElement('td');
          tdCount.textContent = String(c.count || 0);
          const tdDetail = document.createElement('td');
          tdDetail.textContent = String(c.last_detail || '-');
          tr.append(tdCat, tdCount, tdDetail);
          failureCausesBody.appendChild(tr);
        }
      }
    }

    lastFailedTracks = Array.isArray(data.failed_tracks) ? data.failed_tracks : [];
    renderFailedTracksTable(lastFailedTracks);

    const workers = Array.isArray(data.workers) ? data.workers : [];
    renderWorkerActivityLine(workers);
    renderLiveTrackQueue();
    lastLiveLogs = Array.isArray(data.live_logs) ? data.live_logs : [];
    renderLiveLog(lastLiveLogs, workers);
  } catch (_) {}
}

function formatFailedTrackDetail(item) {
  const track = item.title || item.query || item.url || 'Pista desconocida';
  const stage = item.failed_stage || 'YT';
  const err = item.error_detail || 'Sin detalle';
  const cmd = item.ytdlp_command || '';
  return [
    `Pista: ${track}`,
    `Etapa fallida: ${stage}`,
    `Error exacto de yt-dlp: ${err}`,
    cmd ? `Comando: ${cmd}` : '',
  ].filter(Boolean).join('\n');
}

async function copyTextSafe(text, btn) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    }
    if (btn) {
      const orig = btn.textContent;
      btn.textContent = '¡Copiado!';
      setTimeout(() => { btn.textContent = orig; }, 1400);
    }
  } catch (_) {}
}

async function retrySingleFailedTrack(item, btn) {
  const url = String(item.url || '').trim();
  const destVal = String(item.dest_dir || (destInput ? destInput.value.trim() : '')).trim();
  const parsedFmt = parseFormatQuality();
  const fmt = item.audio_format || parsedFmt.format || 'mp3';
  if (btn) setButtonLoading(btn, true, 'Reintentando...');
  try {
    if (url && /^https?:\/\//i.test(url)) {
      await submitDownloadJob({
        url,
        dest_dir: destVal,
        format: fmt,
        quality: parsedFmt.quality || '192',
        skip_duplicates: false,
      }, { monitor: true });
    } else {
      await fetch('/api/telemetry/retry-quarantine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
        body: JSON.stringify({ dest_dir: destVal, format: fmt, quality: parsedFmt.quality || '192' }),
      });
    }
    await loadTelemetry();
  } finally {
    if (btn) setButtonLoading(btn, false);
  }
}

function renderFailedTracksTable(items) {
  if (!failedTracksBody) return;
  failedTracksBody.replaceChildren();
  if (!Array.isArray(items) || items.length === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 4;
    td.className = 'sub';
    td.textContent = 'Sin pistas fallidas registradas';
    tr.appendChild(td);
    failedTracksBody.appendChild(tr);
    return;
  }
  for (const item of items) {
    const tr = document.createElement('tr');
    const tdTrack = document.createElement('td');
    tdTrack.textContent = String(item.title || item.query || item.url || 'Pista desconocida');
    const tdStage = document.createElement('td');
    const stageBadge = document.createElement('span');
    stageBadge.className = 'badge badge-stage';
    stageBadge.textContent = String(item.failed_stage || 'YT');
    tdStage.appendChild(stageBadge);
    const tdErr = document.createElement('td');
    tdErr.className = 'error-detail-cell';
    tdErr.textContent = String(item.error_detail || '-');
    const tdActions = document.createElement('td');
    tdActions.className = 'error-actions-cell';
    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn-secondary btn-xs';
    copyBtn.textContent = 'Copiar detalle';
    copyBtn.addEventListener('click', () => copyTextSafe(formatFailedTrackDetail(item), copyBtn));
    const retryTrackBtn = document.createElement('button');
    retryTrackBtn.type = 'button';
    retryTrackBtn.className = 'btn-secondary btn-xs';
    retryTrackBtn.textContent = 'Reintentar pista';
    retryTrackBtn.addEventListener('click', () => retrySingleFailedTrack(item, retryTrackBtn));
    tdActions.append(copyBtn, retryTrackBtn);
    tr.append(tdTrack, tdStage, tdErr, tdActions);
    failedTracksBody.appendChild(tr);
  }
}

function renderLiveLog(logs, workers) {
  if (!workerLiveLog) return;
  workerLiveLog.replaceChildren();
  const entries = Array.isArray(logs) && logs.length > 0
    ? logs
    : (Array.isArray(workers) ? workers.map((w) => ({
        ts: '',
        level: w.latency_state === 'ERROR' ? 'error' : (w.latency_state === 'SLOW' || w.latency_state === 'RETRYING' ? 'warning' : 'info'),
        stage: w.phase || '',
        message: `Worker #${w.worker_id}: ${w.status || 'idle'}${w.current_track ? ` — ${w.current_track}` : ''}${w.latency_label ? ` [${w.latency_label}]` : ''} (${w.message || ''})`,
      })) : []);
  const filtered = entries.filter((entry) => {
    if (activeLogFilter === 'error') return entry.level === 'error';
    if (activeLogFilter === 'warning') return entry.level === 'warning';
    return true;
  });
  if (filtered.length === 0) {
    const li = document.createElement('li');
    li.className = 'sub';
    li.textContent = 'Sin eventos registrados para este filtro.';
    workerLiveLog.appendChild(li);
    return;
  }
  for (const entry of filtered) {
    const li = document.createElement('li');
    li.className = `live-log-entry is-${entry.level || 'info'}`;
    const prefix = [entry.ts ? `[${entry.ts}]` : '', entry.stage ? `[${entry.stage}]` : ''].filter(Boolean).join(' ');
    li.textContent = prefix ? `${prefix} ${entry.message}` : String(entry.message || '');
    workerLiveLog.appendChild(li);
  }
}

if (copyAllErrorsBtn) {
  copyAllErrorsBtn.addEventListener('click', () => {
    if (!lastFailedTracks || lastFailedTracks.length === 0) return;
    const text = lastFailedTracks.map(formatFailedTrackDetail).join('\n\n---\n\n');
    copyTextSafe(text, copyAllErrorsBtn);
  });
}

if (liveLogFilters) {
  liveLogFilters.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-log-filter]');
    if (!btn) return;
    activeLogFilter = btn.dataset.logFilter || 'all';
    for (const b of liveLogFilters.querySelectorAll('button[data-log-filter]')) {
      b.classList.toggle('is-active', b === btn);
    }
    const workers = (lastTelemetryData && Array.isArray(lastTelemetryData.workers)) ? lastTelemetryData.workers : [];
    renderLiveLog(lastLiveLogs, workers);
  });
}

if (copyLiveLogBtn) {
  copyLiveLogBtn.addEventListener('click', () => {
    if (!workerLiveLog) return;
    const lines = Array.from(workerLiveLog.querySelectorAll('li')).map((li) => li.textContent || '');
    copyTextSafe(lines.join('\n'), copyLiveLogBtn);
  });
}

async function loadDiagnostics() {
  try {
    const destVal = destInput ? destInput.value.trim() : '';
    const url = destVal
      ? `/api/health/diagnostics?dest_dir=${encodeURIComponent(destVal)}`
      : '/api/health/diagnostics';
    const res = await fetch(url);
    if (!res.ok) return;
    const data = await res.json();
    lastDiagnosticsData = data;
    if (diagYtdlpVersion) {
      const ver = data.yt_dlp_version || (data.yt_dlp && data.yt_dlp.version) || 'No disponible';
      diagYtdlpVersion.textContent = String(ver);
    }
    if (diagFfmpegStatus) {
      const ff = data.ffmpeg || {};
      diagFfmpegStatus.textContent = ff.available ? 'Disponible (ffmpeg + ffprobe)' : 'No disponible';
    }
    if (diagDiskFree) {
      const freeBytes = data.disk_free_bytes ?? (data.disk && data.disk.free_bytes) ?? 0;
      diagDiskFree.textContent = formatBytesGB(freeBytes);
    }
  } catch (_) {}
}

if (tabDownloader) {
  tabDownloader.addEventListener('click', () => switchViewTab('downloader'));
}
if (tabLibrary) {
  tabLibrary.addEventListener('click', () => switchViewTab('library'));
}
if (tabTelemetry) {
  tabTelemetry.addEventListener('click', () => switchViewTab('telemetry'));
}
async function updateLiveWorkers(rawVal) {
  const workers = Math.max(1, Math.min(Number.parseInt(rawVal, 10) || 3, 6));
  if (concurrencySelect) concurrencySelect.value = String(workers);
  if (telemetryWorkersSelect) telemetryWorkersSelect.value = String(workers);
  try {
    const res = await fetch('/api/telemetry/workers', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrfToken,
      },
      body: JSON.stringify({ workers }),
    });
    if (res.ok) {
      await loadTelemetry();
    }
  } catch (_) {
  }
}

if (concurrencySelect) {
  concurrencySelect.addEventListener('change', (e) => {
    updateLiveWorkers(e.target.value);
  });
}
if (telemetryWorkersSelect) {
  telemetryWorkersSelect.addEventListener('change', (e) => {
    updateLiveWorkers(e.target.value);
  });
}

if (telemetryRefreshBtn) {
  telemetryRefreshBtn.addEventListener('click', () => {
    loadTelemetry();
    loadDiagnostics();
  });
}
if (retryQuarantineBtn) {
  retryQuarantineBtn.addEventListener('click', async () => {
    setButtonLoading(retryQuarantineBtn, true, 'Reintentando...');
    try {
      const destDir = destInput ? destInput.value.trim() : '';
      const { format, quality } = parseFormatQuality();
      const res = await fetch('/api/telemetry/retry-quarantine', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify({
          dest_dir: destDir,
          format,
          quality,
          use_brave_cookies: braveCookiesCheckbox ? braveCookiesCheckbox.checked : false,
          use_local_cookies: localCookiesCheckbox ? localCookiesCheckbox.checked : false,
          cookies_file: cookiesFileInput ? cookiesFileInput.value.trim() : '',
        }),
      });
      if (res.ok) {
        await loadTelemetry();
      }
    } catch (_) {
    } finally {
      setButtonLoading(retryQuarantineBtn, false);
    }
  });
}

async function handleClearQueue(triggerBtn) {
  if (!window.confirm('¿Vaciar todas las pistas pendientes y en cuarentena?')) {
    return;
  }
  setButtonLoading(triggerBtn, true, 'Vaciando...');
  try {
    const res = await fetch('/api/queue/clear', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrfToken,
      },
      body: JSON.stringify({}),
    });
    if (res.ok) {
      queuedPlaylistsState = [];
      queueTracksState = [];
      activeQueueFilter = 'all';
      renderQueuedPlaylists();
      renderLiveTrackQueue();
      if (libraryQueueList) libraryQueueList.replaceChildren();
      if (libraryQueueSection) libraryQueueSection.hidden = true;
      if (libraryQueueSummary) libraryQueueSummary.textContent = '0 pistas pendientes en cola';
      if (kpiQuarantine) kpiQuarantine.textContent = '0';
      if (retryQuarantineBtn) retryQuarantineBtn.disabled = true;
      await Promise.all([loadTelemetry(), loadLibrary(), loadHistory()]);
    }
  } catch (_) {
  } finally {
    setButtonLoading(triggerBtn, false);
  }
}

document.querySelectorAll('.js-clear-queue-btn').forEach((btn) => {
  btn.addEventListener('click', () => handleClearQueue(btn));
});
if (copyTelemetryReportBtn) {
  copyTelemetryReportBtn.addEventListener('click', async () => {
    const report = JSON.stringify(
      { telemetry: lastTelemetryData, diagnostics: lastDiagnosticsData },
      null,
      2
    );
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(report);
      }
    } catch (_) {}
  });
}
if (libraryRefreshBtn) {
  libraryRefreshBtn.addEventListener('click', loadLibrary);
}

loadTelemetry();
setInterval(loadTelemetry, 3000);
if (librarySyncAllBtn) {
  librarySyncAllBtn.addEventListener('click', async () => {
    setButtonLoading(librarySyncAllBtn, true, 'Sincronizando...');
    const destVal = destInput ? destInput.value.trim() : '';
    const { format, quality } = parseFormatQuality();
    try {
      const res = await fetch('/api/library/sync-all', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify({ dest_dir: destVal, format, quality }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && Array.isArray(data.queued_jobs) && data.queued_jobs.length > 0) {
        switchViewTab('downloader');
        startMonitoring(data.queued_jobs[0].job_id);
      } else {
        await loadLibrary();
      }
    } catch (_) {
      showFormError('Error de conexión al sincronizar las playlists.');
    } finally {
      setButtonLoading(librarySyncAllBtn, false);
    }
  });
}
if (clearFailedHistoryBtn) {
  clearFailedHistoryBtn.addEventListener('click', async () => {
    try {
      await fetch('/api/jobs/clear-failed', {
        method: 'POST',
        headers: { 'X-CSRF-Token': csrfToken },
      });
    } catch (_) {}
    const cleaned = loadHistory().filter(
      (it) => it.status !== 'failed' && it.status !== 'cancelled'
    );
    saveHistory(cleaned);
    renderHistory();
  });
}
if (librarySearch) {
  librarySearch.addEventListener('input', renderLibrary);
}
if (libraryFormatFilter) {
  libraryFormatFilter.addEventListener('change', renderLibrary);
}

if (historySearch) {
  historySearch.addEventListener('input', renderHistory);
}
if (historyPlaylistFilter) {
  historyPlaylistFilter.addEventListener('change', renderHistory);
}
if (showMoreHistoryBtn) {
  showMoreHistoryBtn.addEventListener('click', () => {
    historyDisplayLimit += 20;
    renderHistory();
  });
}

urlInput.addEventListener('input', () => {
  clearTimeout(previewTimer);
  const urls = parseInputUrls(urlInput.value);
  previewTimer = setTimeout(() => handleUrlsChanged(urls), 450);
});

if (previewRefreshBtn) {
  previewRefreshBtn.addEventListener('click', () => {
    const urls = parseInputUrls(urlInput.value);
    const val = urls[0] || '';
    if (val) {
      fetchPreview(val, { refresh: true });
    }
  });
}

if (formatQualitySelect) {
  formatQualitySelect.addEventListener('change', () => {
    const urls = parseInputUrls(urlInput.value);
    const val = urls[0] || '';
    if (val && currentPreview) {
      fetchPreview(val);
    }
  });
}

openFolderBtn.addEventListener('click', async () => {
  clearFormError();
  setButtonLoading(openFolderBtn, true, 'Abriendo...');
  try {
    const res = await fetch('/api/open-folder', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrfToken,
      },
      body: JSON.stringify({ dest_dir: destInput.value.trim() }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      showFormError(err.error || 'No se pudo abrir la carpeta.');
    }
  } catch (_) {
    showFormError('No se pudo comunicar con el servidor.', {
      onRetry: () => openFolderBtn.click(),
    });
  } finally {
    setButtonLoading(openFolderBtn, false);
  }
});

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const urls = parseInputUrls(urlInput.value);
  if (urls.length === 0) {
    showFormError('Ingresa al menos una URL válida de YouTube.');
    return;
  }
  const destDir = destInput.value.trim();
  const { format, quality } = parseFormatQuality();
  const selectedTracks = urls.length === 1 ? getSelectedTrackIndices() : null;

  if (Array.isArray(selectedTracks) && selectedTracks.length === 0) {
    showFormError('Selecciona al menos una canción de la playlist.');
    return;
  }

  const concurrency = concurrencySelect
    ? Number.parseInt(concurrencySelect.value, 10) || 1
    : 1;

  const isAlreadyActive = Boolean(currentJobId && !progressCard.hidden && cancelBtn && !cancelBtn.disabled);
  for (let idx = 0; idx < urls.length; idx += 1) {
    const url = urls[idx];
    const multiMeta = urls.length > 1 ? multiPreviewMap.get(url) : null;
    const previewSource = urls.length === 1 ? currentPreview : multiMeta;
    const payload = {
      url,
      dest_dir: destDir,
      format,
      quality,
      concurrency,
      skip_duplicates: skipDuplicatesCheckbox ? skipDuplicatesCheckbox.checked : false,
      normalize: normalizeCheckbox ? normalizeCheckbox.checked : false,
      use_brave_cookies: braveCookiesCheckbox ? braveCookiesCheckbox.checked : false,
      use_local_cookies: localCookiesCheckbox ? localCookiesCheckbox.checked : false,
      cookies_file: cookiesFileInput ? cookiesFileInput.value.trim() : '',
    };
    if (previewSource && !previewSource.loading && !previewSource.error) {
      if (previewSource.is_playlist && previewSource.title) {
        payload.playlist_title = previewSource.title;
      }
      if (previewSource.thumbnail || previewSource.thumbnail_url) {
        payload.thumbnail_url = previewSource.thumbnail || previewSource.thumbnail_url;
      }
    }
    if (urls.length === 1 && Array.isArray(selectedTracks) && selectedTracks.length > 0) {
      payload.selected_tracks = selectedTracks;
    }
    if (
      previewSource &&
      Array.isArray(previewSource.tracks) &&
      previewSource.tracks.length > 0
    ) {
      const selectedSet =
        urls.length === 1 && Array.isArray(selectedTracks) ? new Set(selectedTracks) : null;
      payload.tracks = previewSource.tracks
        .filter((t) => !selectedSet || selectedSet.has(t.index))
        .map((t) => ({
          index: t.index,
          id: t.id || '',
          title: t.title || '',
          url: t.url || (t.id ? `https://www.youtube.com/watch?v=${t.id}` : ''),
        }));
    }
    const shouldMonitor = !isAlreadyActive && idx === 0;
    const ok = await submitDownloadJob(payload, { monitor: shouldMonitor });
    if (!ok) break;
  }
});

cancelBtn.addEventListener('click', async () => {
  if (!currentJobId) return;
  clearFormError();
  setButtonLoading(cancelBtn, true, 'Cancelando...');
  try {
    const res = await fetch(`/api/jobs/${currentJobId}/cancel`, {
      method: 'POST',
      headers: { 'X-CSRF-Token': csrfToken },
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      setButtonLoading(cancelBtn, false);
      showFormError(err.error || 'No se pudo cancelar la descarga.');
      return;
    }
    setButtonLoading(cancelBtn, false);
    cancelBtn.disabled = true;
  } catch (_) {
    setButtonLoading(cancelBtn, false);
    showFormError('Error de conexión al intentar cancelar la descarga.');
  }
});

init();

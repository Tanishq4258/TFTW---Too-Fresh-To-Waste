/**
 * Too Fresh To Waste (TFTW) — Shared Frontend Config & Security Helpers
 *
 * API URL priority:
 *   1. window.TFTW_API_URL (set before this script loads)
 *   2. <meta name="tftw-api-url" content="https://your-api-domain">
 *   3. localStorage.getItem('tftw_api_url') (handy for local testing)
 *   4. In local dev (localhost / 127.0.0.1 / file://): http://127.0.0.1:8000
 *   5. In production: same origin (window.location.origin)
 */

(function () {
  function resolveApiUrl() {
    if (window.TFTW_API_URL) {
      return String(window.TFTW_API_URL).replace(/\/+$/, '');
    }

    const meta = document.querySelector('meta[name="tftw-api-url"]');
    if (meta && meta.content && meta.content.trim()) {
      return meta.content.trim().replace(/\/+$/, '');
    }

    try {
      const stored = localStorage.getItem('tftw_api_url');
      if (stored && stored.trim()) {
        return stored.trim().replace(/\/+$/, '');
      }
    } catch {
      // Ignore storage errors
    }

    const host = window.location.hostname;
    const isLocal =
      window.location.protocol === 'file:' ||
      host === 'localhost' ||
      host === '127.0.0.1' ||
      host === '';

    return isLocal ? 'http://127.0.0.1:8000' : window.location.origin;
  }

  /**
   * Escape user-provided text before inserting into HTML to prevent XSS.
   */
  function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  /**
   * Validate an image URL so dangerous schemes like javascript: are blocked.
   */
  function safeUrl(value, fallback = 'assets/images/bakery_box.jpg') {
    if (!value) return fallback;
    const url = String(value).trim();
    if (url.startsWith('assets/') || url.startsWith('/')) {
      return escapeHtml(url);
    }
    try {
      const parsed = new URL(url, window.location.origin);
      if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
        return escapeHtml(parsed.href);
      }
    } catch {
      // Invalid URL falls back safely
    }
    return fallback;
  }

  window.TFTW_API_URL = resolveApiUrl();
  window.escapeHtml = escapeHtml;
  window.safeUrl = safeUrl;
})();

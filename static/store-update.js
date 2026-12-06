(() => {
    'use strict';

    const button = document.querySelector('.update-store');
    if (!button) return;
    let exitRequested = false;
    const directButton = document.querySelector('.update-direct');
    const closeButton = document.querySelector('.update-close');
    const actions = document.querySelector('.update-actions');
    const progressArea = document.querySelector('.update-progress');
    const progressLabel = document.querySelector('.update-progress-label');
    const progressBar = document.querySelector('.update-progress-bar');
    const progressValue = document.querySelector('.update-progress-value');
    let updateActive = false;
    let submitting = false;
    let pollTimer = null;
    let disconnected = false;

    function renderUpdate(status) {
        if (!directButton || !actions || !status) return;
        const state = status.state;
        const active = ['preparing', 'checking', 'waiting', 'downloading', 'installing', 'disconnected'].includes(state);
        updateActive = active || submitting;
        directButton.disabled = updateActive || state === 'completed' || state === 'unavailable';
        if (closeButton) closeButton.hidden = state !== 'completed';
        button.setAttribute('aria-disabled', updateActive ? 'true' : 'false');
        button.tabIndex = updateActive ? -1 : 0;
        if (state === 'error' || state === 'canceled') directButton.textContent = actions.dataset.retry;
        // A 0% callback does not tell us how long the Store needs to start.
        // Keep the bar moving until there is measurable download progress.
        const downloadStarting = state === 'downloading' && status.progress === 0;
        const label = downloadStarting ? (actions.dataset.downloadWait || actions.dataset.downloading) :
            (actions.dataset[state] || (['preparing', 'waiting'].includes(state) && actions.dataset.checking));
        if (state !== 'idle' && label) {
            progressArea.hidden = false;
            progressLabel.textContent = label;
            const percent = status.progress;
            if (!downloadStarting && typeof percent === 'number' && Number.isFinite(percent) && percent >= 0 && percent <= 100) {
                progressBar.value = percent;
                progressValue.textContent = `${Math.round(percent)}%`;
            } else {
                progressBar.removeAttribute('value');
                progressValue.textContent = '';
            }
            progressBar.hidden = state === 'disconnected' || (!active && state !== 'completed');
        }
        if (active && !submitting && !exitRequested) {
            window.clearTimeout(pollTimer);
            pollTimer = window.setTimeout(refreshUpdate, 1000);
        }
    }

    async function refreshUpdate() {
        if (exitRequested) return;
        try {
            const response = await fetch('/store-update-install-status', {credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(5000)});
            // A fresh tracker process issues a new session cookie at /.
            if (response.status === 403 && updateActive) {
                window.location.replace('/');
                return;
            }
            if (!response.ok) throw new Error('status unavailable');
            const status = await response.json();
            if (!submitting) {
                // A relaunched tracker has no in-memory installation operation.
                // Let its normal root route decide which screen to show.
                if (disconnected && status.state === 'idle') {
                    window.location.replace('/');
                    return;
                }
                disconnected = false;
                renderUpdate(status);
            }
        } catch (_) {
            // Loss of contact can happen before, during, or after deployment.
            // It is not evidence that installation succeeded.
            if (updateActive && !exitRequested && !submitting) {
                disconnected = true;
                renderUpdate({state: 'disconnected', progress: null});
            }
        }
    }

    if (closeButton) {
        closeButton.addEventListener('click', () => {
            if (closeButton.hidden || exitRequested) return;
            exitRequested = true;
            closeButton.disabled = true;
            fetch('/exit', {method: 'POST', credentials: 'same-origin', keepalive: true}).catch(() => {});
        });
    }

    if (directButton && actions) {
        directButton.addEventListener('click', async () => {
            if (directButton.disabled || exitRequested) return;
            submitting = true;
            renderUpdate({state: 'preparing', progress: null});
            try {
                const response = await fetch('/store-update-install', {method: 'POST', credentials: 'same-origin', signal: AbortSignal.timeout(5000)});
                const result = await response.json();
                if (!response.ok && !result.state) throw new Error('update unavailable');
                submitting = false;
                renderUpdate(result);
            } catch (_) {
                submitting = false;
                window.clearTimeout(pollTimer);
                // The request may have reached the server before it went away.
                disconnected = true;
                renderUpdate({state: 'disconnected', progress: null});
            }
        });
        refreshUpdate();
    }

    // The Store result controls the update requirement. An optional, slower
    // version lookup only enriches this screen and never unlocks the tracker.
    const version = document.getElementById('update-available-version');
    const versionLabel = document.getElementById('update-available-label');
    const deadline = Date.now() + 30000;
    async function refreshVersion() {
        if (exitRequested || !version || !versionLabel || Date.now() >= deadline) return;
        const controller = new AbortController();
        const timeout = window.setTimeout(() => controller.abort(), 3000);
        try {
            const response = await fetch('/store-update-status', {
                credentials: 'same-origin', cache: 'no-store', signal: controller.signal
            });
            if (!response.ok) return;
            const status = await response.json();
            if (exitRequested) return;
            const source = status && status.version_source;
            const value = status && status.available_version;
            if ((source === 'store' || source === 'site') && typeof value === 'string' &&
                /^\d{1,5}(?:\.\d{1,5}){3}$/.test(value) &&
                !(source === 'site' && version.dataset.source === 'store')) {
                version.textContent = value;
                version.dataset.source = source;
                versionLabel.textContent = source === 'site' ? versionLabel.dataset.siteLabel : versionLabel.dataset.storeLabel;
            }
            if (status && status.lookup_pending === true && Date.now() < deadline) {
                window.setTimeout(refreshVersion, 1500);
            }
        } catch (_) {
            // The Store button still works if the optional local lookup fails.
        } finally {
            window.clearTimeout(timeout);
        }
    }
    refreshVersion();

    button.addEventListener('click', event => {
        if (updateActive) {
            event.preventDefault();
            return;
        }
        if (exitRequested || event.defaultPrevented || event.button !== 0 ||
            event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        exitRequested = true;
        // Let the browser open the Store protocol before stopping the local server.
        window.setTimeout(() => {
            fetch('/exit', {method: 'POST', credentials: 'same-origin', keepalive: true})
                .catch(() => {});
        }, 250);
    });
})();

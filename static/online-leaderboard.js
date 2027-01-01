(function () {
  'use strict';
  if (window.onlineLeaderboardReady) return;
  window.onlineLeaderboardReady = true;
  const t = (key, fr) => window.uiT ? window.uiT(key, fr) : fr;
  const nav = document.querySelector('.contente_header_settings');
  const parent = document.querySelector('.cadre_settings_sub');
  if (!nav || !parent) return;
  const tab = document.createElement('button');
  tab.type = 'button'; tab.className = 'btn_menu_settings steam-peer-tab online-ranking-tab'; tab.setAttribute('menu', '7');
  tab.dataset.i18nTitle = tab.dataset.i18nAria = 'online_title';
  tab.dataset.i18nTitleFr = tab.dataset.i18nAriaFr = 'Classement en ligne';
  tab.title = t('online_title', 'Classement en ligne');
  tab.setAttribute('aria-label', tab.title);
  tab.innerHTML = '<img src="/static/page-icon-ranking.png" alt="">';
  const profileTab = nav.querySelector('[menu="3"]');
  nav.insertBefore(tab, profileTab ? profileTab.nextSibling : nav.querySelector('[menu="4"]'));
  const section = document.createElement('section');
  section.className = 'contente_settings hide online-settings'; section.setAttribute('setting', '7');
  section.innerHTML = '<div class="form_single"><label class="form_single_left" for="online_enabled" data-online="online_participate">Participer au classement</label><div class="form_single_right"><input id="online_enabled" type="checkbox"></div></div><div class="form_single online-steam-state-row"><span class="form_single_left" data-online="online_steam_status_label">Compte Steam</span><div class="form_single_right"><span id="online_steam_state" class="online-steam-state" role="status" aria-live="polite"></span><button type="button" id="online_steam_login_button" data-online="online_steam_login" hidden>Connecter mon compte Steam</button></div></div><div class="form_single"><label class="form_single_left" for="online_steam" data-online="online_steam_share">Partager mon profil Steam</label><div class="form_single_right"><input id="online_steam" type="checkbox"></div></div><div class="form_single"><span class="form_single_left" data-online="online_recovery_label">Récupérer une installation</span><div class="form_single_right"><button type="button" id="online_recover" data-online="online_recovery_start">Récupérer</button></div></div>';
  const nextStep = document.createElement('div');
  nextStep.className = 'online-participation-step'; nextStep.hidden = true;
  nextStep.innerHTML = '<span id="online_step_hint" role="status" aria-live="polite"></span><button type="button" aria-describedby="online_step_hint"></button>';
  const stepHint = nextStep.querySelector('span'), stepAction = nextStep.querySelector('button');
  section.firstElementChild.after(nextStep);
  const disableAll = document.createElement('div');
  disableAll.className = 'form_single online-disable-all'; disableAll.hidden = true;
  disableAll.innerHTML = '<span class="form_single_left" id="online_all_label"></span><div class="form_single_right"><button type="button" aria-describedby="online_all_label"></button></div>';
  section.appendChild(disableAll);
  const copyControls = `
    <button type="button" class="online-copy-diagnostic" data-online="online_diagnostic_copy"></button>
    <p class="online-copy-status" role="status" aria-live="polite"></p>
    <textarea class="online-copy-manual" readonly hidden dir="ltr" rows="4" spellcheck="false"></textarea>`;
  const characterDialog = document.createElement('dialog'); characterDialog.className = 'tracker-dialog online-character-dialog';
  characterDialog.setAttribute('aria-labelledby', 'online_character_dialog_title');
  characterDialog.setAttribute('aria-describedby', 'online_character_name');
  characterDialog.innerHTML = `
    <div class="online-character-details" tabindex="0">
      <header class="tracker-dialog-header"><p class="online-character-name" id="online_character_name"></p></header>
      <div class="tracker-dialog-body">
        <h2 id="online_character_dialog_title"></h2>
        <p data-character-help></p><p data-character-sharing></p><p data-character-stop></p>
        <details><summary data-sharing-title></summary><p data-character-rich></p>
          <p data-character-observations></p><p data-character-scope></p></details>
        <details><summary data-withdraw-title></summary><p data-character-withdraw></p></details>
        <details class="online-character-diagnostic"><summary></summary><pre></pre>${copyControls}</details>
      </div>
    </div>
    <div class="online-character-feedback">
      <p id="online_character_message" class="online-character-error" role="status" aria-live="polite"></p>
      <button type="button" data-character-retry hidden></button>
    </div>
    <div class="tracker-dialog-actions online-dialog-actions">
      <button class="tracker-cancel" type="button" data-character-close autofocus></button>
      <button type="button" data-character-no></button>
      <button class="tracker-accept" type="button" data-character-yes aria-describedby="online_character_message"></button>
    </div>`;
  document.body.appendChild(characterDialog);
  const characterName = characterDialog.querySelector('.online-character-name');
  const characterError = characterDialog.querySelector('.online-character-error');
  const characterClose = characterDialog.querySelector('[data-character-close]');
  const characterNo = characterDialog.querySelector('[data-character-no]');
  const characterYes = characterDialog.querySelector('[data-character-yes]');
  const characterRetry = characterDialog.querySelector('[data-character-retry]');
  const characterDiagnostic = characterDialog.querySelector('.online-character-diagnostic');
  const sharingNotice = document.createElement('p');
  sharingNotice.className = 'online-sharing-notice'; sharingNotice.setAttribute('role', 'status');
  sharingNotice.setAttribute('aria-live', 'polite'); sharingNotice.hidden = true; section.appendChild(sharingNotice);
  let migrationPending = false;
  let characterSnapshot = null, characterBusy = false, characterPreparing = false, characterOpening = false, characterRequest = 0, lastParticipationSettings = null;
  let dialogCharacterId = null, dialogSelectionInvalid = false, characterFailure = '';
  const characterBlocked = () => !!characterSnapshot && (characterSnapshot.tracking_active === true || characterSnapshot.active_combat === true || characterSnapshot.change_blocked === true);
  const canRequestStop = () => characterSnapshot?.tracking_active === true && !characterSnapshot.active_combat;
  function needsSelection() {
    const s = characterSnapshot;
    if (!s || s.state !== 'ready') return false;
    if (s.requires_selection === true || s.preview_requires_selection !== undefined) return true;
    // Mirror the service's single unambiguous match requirement. The service
    // still independently verifies the save and selection before any grant.
    if (!s.selected || !Array.isArray(s.characters) || !s.characters.length) return false;
    return s.characters.filter(c => Array.isArray(c.candidates) && c.candidates.length === 1 &&
      c.candidates[0].id === s.selected.id && c.candidates[0].match === 'consistent_unverified').length !== 1;
  }
  const validSnapshot = () => !!characterSnapshot && characterSnapshot.state === 'ready' &&
    !!characterSnapshot.snapshot_token && !needsSelection();
  function consentDialogFlags() {
    // These three flags describe the current dialog and are unknown to the server.
    return ['selection_changed=' + (dialogSelectionInvalid ? 'yes' : 'no'),
      'can_allow=' + (characterYes.disabled ? 'no' : 'yes'),
      'consent_error=' + (characterFailure || 'none')].join('\n');
  }
  function renderConsentDiagnostic() {
    // Only fixed codes and flags. No name, account, profile ID, token or server response.
    const s = characterSnapshot || {}, online = lastParticipationSettings || {};
    const states = ['ready', 'loading', 'no_save', 'copy_error', 'unsupported_save', 'account_selection_required', 'stale_snapshot', 'error'];
    const flag = value => value === true ? 'yes' : value === false ? 'no' : 'unknown';
    characterDiagnostic.querySelector('summary').textContent = t('diagnostics_title', 'Diagnostic');
    characterDiagnostic.querySelector('pre').textContent = [
      'character_state=' + (states.includes(s.state) ? s.state : 'unavailable'),
      'selected=' + flag(!!s.selected), 'snapshot_ready=' + flag(validSnapshot()),
      'requires_selection=' + flag(s.requires_selection),
      'tracking=' + flag(s.tracking_active), 'combat=' + flag(s.active_combat), 'blocked=' + flag(s.change_blocked),
      'character_consent=' + flag(s.selected && s.selected.ranking_consent),
      'configured=' + flag(online.configured), 'enabled=' + flag(online.enabled),
      consentDialogFlags()
    ].join('\n');
  }
  function renderCharacterControls() {
    const selected = characterSnapshot && characterSnapshot.selected;
    const decision = selected && selected.ranking_consent;
    characterBanner.hidden = !selected?.name;
    characterBanner.querySelector('span').textContent = t('character_data_scope_current', 'Personnage sélectionné');
    characterBanner.querySelector('strong').textContent = selected?.name || '';
    characterBanner.querySelector('small').textContent = selected?.level ? t('leaderboard_level', 'Niveau') + ' ' + selected.level : '';
    renderParticipationStep(selected);
    // Withdrawal remains available while tracking or without a fresh save;
    // granting consent still requires an idle tracker and a valid snapshot.
    check.disabled = characterBusy || characterPreparing || !selected;
    check.checked = decision === true;
    check.title = selected ? '' : stepHint.textContent;
    check.dispatchEvent(new Event('tracker-setting-render'));
    characterDialog.querySelector('h2').textContent = t('character_select_ranking_question', 'Autorisez-vous ce personnage à participer au classement ?');
    if (!dialogSelectionInvalid) characterName.textContent = selected && selected.name || '';
    characterDialog.querySelector('[data-character-help]').textContent = t('character_select_ranking_help', 'Si vous acceptez, son nom, son niveau, son avatar, ses statistiques existantes et ses futurs combats pourront être publiés après activation générale et connexion Steam.');
    characterDialog.querySelector('[data-character-sharing]').textContent = t('online_encounters_summary', 'Le site pourra aussi publier les SteamID et les pseudos des joueurs rencontrés après votre accord.');
    characterDialog.querySelector('[data-sharing-title]').textContent = t('online_sharing_details', 'Données du personnage et des rencontres');
    characterDialog.querySelector('[data-withdraw-title]').textContent = t('online_withdraw_details', 'Retrait de l’accord');
    characterDialog.querySelector('[data-character-rich]').textContent = t('rich_data_details', 'Avec votre accord, le serveur reçoit pour ce personnage sa classe de départ, son niveau, l’identifiant de son arme et son temps de jeu, ainsi que la version et le type de compilation du tracker. Ces informations pourront servir aux futures fonctionnalités du site.');
    characterDialog.querySelector('[data-character-observations]').textContent = t('observation_data_details', 'Avec votre accord pour ce personnage, le site pourra publier les SteamID et pseudos des joueurs rencontrés, leurs rôles, événements et résultats, l’hôte, la date, la durée et le ping moyen disponibles. Leurs noms en jeu et pays estimés disponibles peuvent aussi être publiés.');
    characterDialog.querySelector('[data-character-scope]').textContent = t('observation_data_future_only', 'Seules les nouvelles rencontres observées après votre accord pourront être envoyées. Les rencontres antérieures ne seront pas envoyées rétroactivement.');
    characterDialog.querySelector('[data-character-stop]').textContent = t('character_select_ranking_stop', 'Refuser arrête les futurs envois ; une fiche déjà publiée peut rester en ligne.');
    characterDialog.querySelector('[data-character-withdraw]').textContent = t('rich_data_withdraw', 'Vous pouvez retirer votre accord ; une demande de suppression sera réessayée si le serveur est indisponible.') + ' ' + t('observation_data_withdraw', 'Vous pouvez retirer votre accord à tout moment. Les nouveaux envois cessent ; le retrait reste en attente jusqu’à confirmation. Les observations liées à cet accord, à ce personnage et à cette installation sont supprimées après confirmation. Les signalements indépendants et les anciennes données non attribuables peuvent rester.');
    characterClose.textContent = t('character_select_close', 'Fermer');
    characterNo.textContent = t('character_select_ranking_no', 'Non, garder local');
    characterYes.textContent = t('character_select_ranking_yes', 'Oui, autoriser');
    characterClose.disabled = characterBusy;
    characterNo.disabled = characterBusy || characterPreparing || dialogSelectionInvalid || !selected;
    characterYes.disabled = characterNo.disabled || !validSnapshot() || characterBlocked();
    characterYes.title = characterBlocked() ? consentMessage() : '';
    characterRetry.hidden = characterBusy || characterPreparing || dialogSelectionInvalid || !characterYes.disabled;
    characterRetry.textContent = canRequestStop() ? t('tray_stop_tracking', 'Arrêter le suivi') :
      characterBlocked() ? t('online_steam_retry', 'Réessayer') :
      needsSelection() ? t('character_select_change', 'Changer de personnage') : t('character_select_refresh', 'Actualiser les personnages');
    if (characterDialog.open && !characterBusy && !characterPreparing && characterYes.disabled && characterFailure !== 'stop_failed') {
      characterError.textContent = consentMessage();
    }
    renderConsentDiagnostic();
    characterNo.setAttribute('aria-pressed', String(decision === false));
    characterYes.setAttribute('aria-pressed', String(decision === true));
    const rich = selected && selected.rich_consent || {};
    const observation = selected && selected.observation_consent || {};
    let notice = '';
    if (observation.reconnect_required === true) notice = t('observation_data_reconnect', 'Retrait en attente : reconnectez l’ancienne installation ou l’ancien compte. La suppression ne peut pas être garantie.');
    else if (observation.delete_pending === true) notice = t('observation_data_pending', 'Retrait en attente de confirmation par le serveur.');
    else if (rich.delete_pending === true) notice = t('rich_data_pending', 'Suppression en attente de confirmation par le serveur.');
    else if (selected && selected.ranking_bundle_reconnect_required === true) notice = t('observation_identity_in_use', 'Pour changer d’installation, désactivez la participation au classement des personnages concernés sur l’ancienne installation et attendez la confirmation.');
    else if (selected && selected.ranking_bundle_pending === true) notice = t('rich_data_queued', 'En attente de synchronisation');
    sharingNotice.textContent = notice; sharingNotice.hidden = !notice;
  }
  async function refreshCharacterControls(readSave = false) {
    const request = ++characterRequest;
    try {
      const selected = characterSnapshot && characterSnapshot.selected;
      const response = readSave ? await fetch('/characters/refresh', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(selected && selected.account_id ? {account_id:selected.account_id} : {})
      }) : await fetch('/characters/status', {cache:'no-store'});
      const value = await response.json();
      if (!response.ok) throw new Error('request');
      if (request !== characterRequest) return;
      characterSnapshot = value;
    } catch (_) {
      if (request === characterRequest) {
        // A failed copy must never allow a grant using the previous token.
        // Withdrawal still uses the selected ID, verified again by the service.
        characterSnapshot = readSave && characterSnapshot && characterSnapshot.selected ?
          {state:'copy_error', selected:characterSnapshot.selected} : null;
        if (characterDialog.open) characterFailure = 'status_unavailable';
      }
    }
    if (request === characterRequest) {
      if (characterDialog.open && dialogCharacterId && characterSnapshot &&
          (!characterSnapshot.selected || characterSnapshot.selected.id !== dialogCharacterId)) {
        dialogSelectionInvalid = true;
        characterError.textContent = t('online_character_selection_changed', 'Le personnage sélectionné a changé. Fermez cette fenêtre et recommencez.');
      }
      renderCharacterControls();
      if (lastParticipationSettings) updateParticipationNotice(lastParticipationSettings);
    }
    return characterSnapshot;
  }
  function consentMessage() {
    if (dialogSelectionInvalid) return t('online_character_selection_changed', 'Le personnage sélectionné a changé. Fermez cette fenêtre et recommencez.');
    if (characterSnapshot?.active_combat) return t('online_character_combat', 'Le suivi reste actif. Attendez la fin du combat, puis réessayez.');
    if (characterBlocked()) return t('online_character_busy', 'Arrêtez le suivi et attendez la fin des opérations avant de modifier ce choix.');
    if (needsSelection()) return t('character_selection_required', 'Choisissez un personnage avant de continuer.');
    if (validSnapshot()) return '';
    if (characterSnapshot && characterSnapshot.state === 'no_save') return t('character_select_no_save', 'Aucune sauvegarde disponible. Lancez le jeu ou vérifiez son emplacement, puis réessayez.');
    if (characterSnapshot && characterSnapshot.state === 'unsupported_save') return t('character_select_unsupported', 'Cette sauvegarde est illisible. Aucun personnage n’a été sélectionné.');
    return t('online_character_snapshot_unavailable', 'La sauvegarde du personnage n’est pas prête. Actualisez les personnages, puis réessayez.');
  }

  async function prepareConsent({retry = false, stale = false, stopRequested = false} = {}) {
    if (!characterDialog.open || characterPreparing || dialogSelectionInvalid) return;
    characterPreparing = true;
    let stopped = false;
    try {
      characterError.textContent = t('character_select_loading', 'Lecture des personnages…');
      renderCharacterControls();
      if (retry || stale) await refreshCharacterControls();
      if (!characterDialog.open || dialogSelectionInvalid) return;
      if (characterBlocked()) {
        // Only the visible Stop action can stop tracking. Opening, refreshing,
        // withdrawing and retrying an expired snapshot are read-only here.
        if (stopRequested && canRequestStop()) {
          characterError.textContent = t('online_character_stopping', 'Arrêt du suivi en cours…');
          if (typeof window.trackerStopForConsent !== 'function') throw new Error('stop_unavailable');
          await window.trackerStopForConsent();
          stopped = true;
        } else {
          characterError.textContent = consentMessage();
          return;
        }
        const deadline = Date.now() + 10000;
        while (characterDialog.open && !dialogSelectionInvalid && characterBlocked() && Date.now() < deadline) {
          await refreshCharacterControls();
          if (!characterDialog.open || dialogSelectionInvalid || !characterBlocked()) break;
          await new Promise(resolve => setTimeout(resolve, 250));
        }
      }
      if (!characterDialog.open || dialogSelectionInvalid) return;
      // GET status only describes the cached copy. Re-read the selected
      // account's save once without changing selection or granting consent.
      if (characterSnapshot && !characterBlocked() && (stale || !validSnapshot())) {
        characterError.textContent = t('character_select_loading', 'Lecture des personnages…');
        await refreshCharacterControls(true);
      }
      if (!characterDialog.open) return;
      characterError.textContent = consentMessage() ||
        (stale ? t('character_select_ranking_required', 'Choisissez Oui ou Non pour ce personnage.') :
         stopped ? t('online_character_stopped', 'Le suivi a été arrêté.') : '');
    } catch (error) {
      if (error.message === 'active_combat' && characterSnapshot) {
        characterSnapshot.active_combat = true;
        characterError.textContent = consentMessage();
      } else {
        characterFailure = 'stop_failed';
        characterError.textContent = t('tray_stop_error', 'Impossible d’arrêter le suivi.');
      }
    } finally {
      characterPreparing = false;
      renderCharacterControls();
    }
  }

  async function openCharacterConsent(selectedId) {
    if (characterOpening || characterDialog.open || dialog.open) return;
    characterOpening = true;
    try {
      await refreshCharacterControls();
      const selected = characterSnapshot && characterSnapshot.selected;
      if (!selected || (selectedId && selected.id !== selectedId) || check.disabled || characterDialog.open || dialog.open) return;
      characterFailure = characterError.textContent = '';
      dialogCharacterId = selected.id;
      dialogSelectionInvalid = false;
      characterDialog.querySelectorAll('details').forEach(section => { section.open = false; });
      renderCharacterControls();
      characterDialog.showModal();
      characterDialog.querySelector('.online-character-details').scrollTop = 0;
      if (characterBlocked() || !validSnapshot()) await prepareConsent();
    } finally { characterOpening = false; }
  }
  characterRetry.addEventListener('click', () => {
    if (!characterDialog.open || characterPreparing || characterBusy || dialogSelectionInvalid) return;
    if (!characterBlocked() && needsSelection() && window.trackerCharacterPicker) {
      characterDialog.close();
      window.trackerCharacterPicker.open();
      return;
    }
    characterFailure = '';
    prepareConsent({retry:true, stopRequested:canRequestStop()});
  });
  characterClose.addEventListener('click', () => { if (!characterBusy) characterDialog.close(); });
  characterDialog.addEventListener('cancel', event => { if (characterBusy) event.preventDefault(); });
  async function saveCharacterConsent(consent) {
    const snapshot = characterSnapshot, selected = snapshot && snapshot.selected;
    if (!characterDialog.open || characterBusy || characterPreparing || dialogSelectionInvalid || !selected ||
        selected.id !== dialogCharacterId || (consent && (characterBlocked() || !validSnapshot()))) return;
    characterBusy = true; characterFailure = characterError.textContent = ''; renderCharacterControls();
    try {
      const payload = {character_id:selected.id, consent:consent, snapshot_token:snapshot.snapshot_token || ''};
      const response = await fetch('/characters/consent', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
      const value = await response.json();
      if (!response.ok) { const failure = new Error('request'); failure.code = value.error; throw failure; }
      characterSnapshot = value.status;
      window.trackerSelectedCharacter = value.status && value.status.selected || null;
      window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:window.trackerSelectedCharacter}));
      characterDialog.close();
      if (consent && !enabled && !participationBlocked(lastParticipationSettings)) showDialog(false);
      else if (consent && enabled) sync();
    } catch (error) {
      characterFailure = ['busy', 'stale_snapshot', 'confirmation_required', 'character_selection_changed',
        'not_configured', 'observation_deletion_pending', 'observation_withdrawal_pending', 'rich_deletion_pending']
        .includes(error.code) ? error.code : 'request_failed';
      if (error.code === 'character_selection_changed') {
        dialogSelectionInvalid = true;
        characterError.textContent = consentMessage();
        return;
      }
      if (consent && ['stale_snapshot', 'confirmation_required'].includes(error.code)) {
        // Never replay the original grant against a new snapshot.
        await prepareConsent({stale:true});
        return;
      }
      const message = error.code === 'busy' ? ['online_character_busy', 'Arrêtez le suivi et attendez la fin des opérations avant de modifier ce choix.'] :
        ['observation_deletion_pending', 'observation_withdrawal_pending'].includes(error.code) ? ['observation_data_pending', 'Retrait en attente de confirmation par le serveur.'] :
        error.code === 'rich_deletion_pending' ? ['rich_data_pending', 'Suppression en attente de confirmation par le serveur.'] :
        error.code === 'not_configured' ? ['online_not_configured', 'Serveur du classement non configuré.'] :
        ['character_select_select_error', 'Impossible d’enregistrer ce choix. Réessayez.'];
      characterError.textContent = t(message[0], message[1]);
    } finally { characterBusy = false; renderCharacterControls(); }
  }
  characterNo.addEventListener('click', () => saveCharacterConsent(false));
  characterYes.addEventListener('click', () => saveCharacterConsent(true));
  const eventReview = document.createElement('div'); eventReview.className = 'form_single online-event-review'; eventReview.hidden = true;
  eventReview.innerHTML = '<span class="form_single_left" data-online="online_conditions_label">Conditions du classement</span><div class="form_single_right"><button type="button" data-online="online_conditions_review">Consulter</button></div>';
  nextStep.after(eventReview);
  const serverConsentReview = document.createElement('div'); serverConsentReview.className = 'form_single online-server-consent-review'; serverConsentReview.hidden = true;
  serverConsentReview.innerHTML = '<span class="form_single_left" data-online="online_conditions_label">Conditions du classement</span><div class="form_single_right"><button type="button" data-online="online_conditions_review">Consulter</button></div>';
  section.appendChild(serverConsentReview);
  const serverMove = document.createElement('div'); serverMove.className = 'form_single online-server-move'; serverMove.hidden = true;
  serverMove.innerHTML = '<span class="form_single_left" data-online="online_title">Classement en ligne</span><div class="form_single_right"><button type="button" data-online="online_server_move_button">Utiliser le serveur public</button></div>';
  section.appendChild(serverMove);
  const serverMoveNotice = document.createElement('p'); serverMoveNotice.className = 'online-server-move-notice'; serverMoveNotice.setAttribute('role', 'status'); serverMoveNotice.hidden = true; section.appendChild(serverMoveNotice);
  const observationConflictNotice = document.createElement('p');
  observationConflictNotice.className = 'online-observation-conflict';
  observationConflictNotice.setAttribute('role', 'status');
  observationConflictNotice.setAttribute('aria-live', 'polite');
  observationConflictNotice.dataset.online = 'steam_observation_conflicts_notice';
  observationConflictNotice.hidden = true;
  section.appendChild(observationConflictNotice);
  const participationReport = document.createElement('div');
  participationReport.className = 'form_single online-participation-report';
  participationReport.innerHTML = `
    <span class="form_single_left" id="participation_report_label" data-online="diagnostics_title"></span>
    <div class="form_single_right">
      ${copyControls}
      <a href="/diagnostics/participation" target="_blank" rel="noopener" id="participation_report_link"
         aria-labelledby="participation_report_link participation_report_label" data-online="online_conditions_review"></a>
    </div>`;
  section.appendChild(participationReport);
  function enableDiagnosticCopy(container, dialogFlags) {
    const button = container.querySelector('.online-copy-diagnostic');
    const status = container.querySelector('.online-copy-status');
    const manual = container.querySelector('.online-copy-manual');
    let clearTimer;
    function feedback(key) {
      if (key) status.dataset.online = key;
      else delete status.dataset.online;
      status.textContent = key ? t(key, fallbacks[key]) : '';
      if (key) (manual.hidden ? status : manual).scrollIntoView({block:'nearest'});
    }
    function reset() {
      clearTimeout(clearTimer);
      manual.hidden = true;
      manual.value = '';
      feedback('');
    }
    if (dialogFlags) characterDialog.addEventListener('close', reset);
    button.addEventListener('click', async () => {
      if (button.disabled) return;
      reset();
      button.disabled = true;
      const extra = dialogFlags ? dialogFlags() : '';
      try {
        // Only the shareable plain-text report may reach the clipboard.
        const response = await fetch('/diagnostics/participation', {
          cache:'no-store', mode:'same-origin', redirect:'error'
        });
        if (!response.ok || response.headers.get('Content-Type')?.split(';')[0] !== 'text/plain') {
          throw new Error('report_unavailable');
        }
        const report = (await response.text()).trim();
        if (!report.startsWith('Elden Ring PvP Tracker\nversion=') || !report.includes('\nsync=')) {
          throw new Error('report_unavailable');
        }
        if (dialogFlags && !characterDialog.open) return;
        const text = extra ? report + '\n' + extra : report;
        try {
          await navigator.clipboard.writeText(text);
          feedback('online_diagnostic_copied');
          clearTimer = setTimeout(reset, 6000);
        } catch (_) {
          // A denied or unavailable Clipboard API still allows a manual copy.
          manual.value = text;
          manual.setAttribute('aria-label', t('diagnostics_title', 'Diagnostic'));
          manual.hidden = false;
          manual.focus();
          manual.select();
          feedback('online_diagnostic_manual');
        }
      } catch (_) {
        feedback('online_diagnostic_unavailable');
      } finally {
        button.disabled = false;
      }
    });
  }
  enableDiagnosticCopy(participationReport);
  enableDiagnosticCopy(characterDiagnostic, consentDialogFlags);
  const localMigrationNotice = document.createElement('p');
  localMigrationNotice.className = 'online-local-migration-notice';
  localMigrationNotice.dataset.online = 'legacy_local_migration_pending';
  localMigrationNotice.setAttribute('role', 'status');
  localMigrationNotice.setAttribute('aria-live', 'polite');
  localMigrationNotice.hidden = true;
  section.prepend(localMigrationNotice);
  parent.appendChild(section);
  const narrowSettings = window.matchMedia('(max-width: 760px)');
  function uncoverParticipation() {
    if (!section.getClientRects().length) return;
    if (typeof window.uncoverActivePage === 'function') return window.uncoverActivePage();
    if (narrowSettings.matches && document.body.classList.contains('profile-sidebar-open') &&
        typeof window.setSidebarOpen === 'function') window.setSidebarOpen(false, false);
  }
  narrowSettings.addEventListener('change', uncoverParticipation);
  tab.addEventListener('click', () => {
    nav.querySelectorAll('.btn_menu_settings').forEach(n => n.classList.remove('active_setting'));
    tab.classList.add('active_setting'); parent.querySelectorAll('.contente_settings').forEach(n => n.classList.add('hide'));
    section.classList.remove('hide');
    uncoverParticipation();
    refreshCharacterControls();
    const heading = document.querySelector('.settings-panel .settings-section-title'); if (heading) heading.textContent = t('online_title', 'Classement en ligne');
    if (['not_configured', 'offline', 'restart_required', 'profile_required', 'server_changed', 'server_move_required', 'partial_identity', 'server_transition_blocked', 'fresh_consent_required', 'invalid_statistics', 'event_consent_required', 'event_conflict', 'server_update_required', 'baseline_wait', 'baseline_conflict', 'character_sync_conflict', 'character_account_mismatch', 'character_selection_required', 'character_recovery_error', 'character_consent_required', 'legacy_character_consent_required', 'character_consent_initialization_required', 'legacy_remote_name_mismatch', 'legacy_remote_name_missing', 'delete_pending', 'language_remove_pending', 'steam_cancel_pending', 'steam_remove_pending', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(activeState)) { noticeAllowed = true; show(activeState); }
    if (enabled) refreshSteamConnection();
  });
  const dialog = document.createElement('dialog'); dialog.className = 'tracker-dialog online-dialog';
  dialog.innerHTML = `
    <header class="tracker-dialog-header"><h2 id="online_dialog_title"></h2></header>
    <p class="online-recovery-status" hidden></p>
    <div id="online_dialog_text" class="tracker-dialog-body" role="status" aria-live="polite"></div>
    <pre class="online-diagnostic" id="online_diagnostic" hidden><code></code></pre>
    <input id="online_steam_code" type="text" inputmode="numeric" dir="ltr" pattern="[0-9]{8}" maxlength="8" placeholder="––––––––" autocomplete="one-time-code" hidden>
    <select id="online_recovery_select" hidden></select>
    <div class="tracker-dialog-actions online-dialog-actions">
      <button class="tracker-cancel" type="button" id="online_cancel"></button>
      <button type="button" id="online_keep"></button>
      <button class="tracker-accept" type="button" id="online_accept"></button>
    </div>`;
  dialog.setAttribute('aria-labelledby', 'online_dialog_title'); document.body.appendChild(dialog);
  const check = document.getElementById('online_enabled');
  const steamCheck = document.getElementById('online_steam');
  const steamState = document.getElementById('online_steam_state');
  const steamLoginButton = document.getElementById('online_steam_login_button');
  const recoveryButton = document.getElementById('online_recover');
  const characterBanner = document.createElement('header');
  characterBanner.className = 'online-character-banner';
  characterBanner.hidden = true;
  characterBanner.innerHTML = '<span></span><strong></strong><small></small>';
  check.closest('.form_single').before(characterBanner);
  check.closest('.form_single').classList.add('online-character-choice');
  recoveryButton.closest('.form_single').classList.add('online-recovery-row');
  // Keep the all-character action separate from the current character's choice.
  section.append(disableAll);
  function addHelp(input, key, fallback) {
    if (!window.attachSettingsInfo) return;
    const description = document.createElement('p');
    description.dataset.i18n = key; description.dataset.i18nFr = fallback;
    description.textContent = t(key, fallback);
    const descriptions = [description];
    if (key === 'online_explain') {
      const presence = document.createElement('p');
      presence.dataset.i18n = 'online_presence_notice';
      presence.dataset.i18nFr = 'Pour les participants, le classement peut afficher publiquement que leur tracker a été actif récemment.';
      presence.textContent = t(presence.dataset.i18n, presence.dataset.i18nFr);
      descriptions.push(presence);
    }
    window.attachSettingsInfo(input.closest('.form_single'), descriptions, 'settings_info_' + input.id);
  }
  addHelp(check, 'online_explain', 'La participation est facultative. Le tracker reste utilisable hors ligne.');
  addHelp(steamCheck, 'online_steam_help', 'Publie un lien vers votre compte Steam vérifié. Vous pouvez retirer votre accord à tout moment. Les changements sont appliqués au démarrage du tracker, à l’ouverture du classement ou lors de son actualisation.');
  addHelp(recoveryButton, 'online_recovery_help', 'Retrouvez une ancienne installation associée à votre compte Steam pour conserver son score publié. Une nouvelle confirmation Steam est nécessaire ; l’accès de l’ancienne installation sera désactivé.');
  if (window.initSettingsYesNo) window.initSettingsYesNo(section);
  const mainStatus = document.createElement('p'); mainStatus.className = 'online-main-status'; mainStatus.setAttribute('role', 'status');
  const content = document.querySelector('.app-content'); if (content) content.prepend(mainStatus);
  const profileAction = document.createElement('button');
  profileAction.type = 'button'; profileAction.className = 'online-profile-action';
  profileAction.addEventListener('click', () => {
    if (window.openProfileCapture) window.openProfileCapture();
  });
  let enabled = false, pending = false, busy = false, timer, steamConnection = 'disconnected', steamCheckGeneration = 0, lastSteamCheckAt = 0, loginGeneration = 0, loginPopup = null, startedParticipation = false, languageAllowed = false, supportsObservation = false, recoveryMode = false, transitionNonce = '', settingsGeneration = 0;
  const fallbacks = {online_title:'Classement en ligne', online_participate:'Participer au classement', online_invitation_action:'Rejoignez le classement en ligne et comparez vos résultats avec les autres joueurs.', sidebar_guidance_hint:'Cliquez dans le cadre pour accéder à cette option.', online_steam_status_label:'Compte Steam', online_steam_login:'Connecter mon compte Steam', online_steam_share:'Partager mon profil Steam', online_explain:'La participation est facultative. Le tracker reste utilisable hors ligne.', online_mode:'Mode', online_refresh:'Actualiser', online_name:'Pseudo', online_level:'Niveau', online_wins:'Victoires', online_losses:'Défaites', arena:'Arène 1v1', invasion:'Invasion', defense:'Monde envahi', online_previous:'Précédent', online_next:'Suivant'};
  fallbacks.legacy_local_migration_pending = 'Une ancienne identité du classement local est conservée. Le classement local est suspendu en attendant sa migration ; vos statistiques locales restent disponibles.';
  fallbacks.legacy_local_migration_unverifiable = 'La vérification d’une ancienne identité locale est impossible. Le classement local est suspendu ; vos statistiques locales restent disponibles.';
  // Build this card in JavaScript too, so it works with an already cached template.
  const guidanceContainer = document.querySelector('.sidebar-guidance');
  const participationNotice = document.createElement('div');
  participationNotice.className = 'carde_info'; participationNotice.setAttribute('info', 'online-leaderboard');
  participationNotice.setAttribute('role', 'button'); participationNotice.tabIndex = 0; participationNotice.hidden = true;
  participationNotice.innerHTML = '<div class="header_carde_info"><h5 data-online="online_title"></h5><div class="carde_banner_info"><img src="/static/page-icon-ranking.png" alt=""></div></div><p data-online="online_invitation_action"></p><p class="sidebar-guidance-action" data-online="sidebar_guidance_hint"></p>';
  if (guidanceContainer) guidanceContainer.appendChild(participationNotice);
  function participationBlocked(s) {
    return migrationPending || !s || s.configured === false || s.migration_available === true || s.partial_identity === true || s.transition_blocked === true || s.server_consent_required === true || ['syncing', 'delete_pending', 'language_remove_pending', 'steam_cancel_pending', 'steam_remove_pending', 'server_changed', 'server_move_required', 'partial_identity', 'server_transition_blocked', 'fresh_consent_required'].includes(s.state);
  }
  function renderParticipationStep(selected) {
    const s = lastParticipationSettings;
    let hint = '', action = '', label = '';
    if (!selected && characterSnapshot) {
      hint = t('character_selection_required', 'Choisissez un personnage avant de continuer.');
      action = 'pick';
      label = t('character_select_title', 'Choisir un personnage');
    } else if (!characterSnapshot || !s) {
      hint = t('online_offline', 'Synchronisation indisponible. Vos statistiques restent enregistrées localement.');
      action = 'retry';
      label = t('online_steam_retry', 'Réessayer');
    } else if (s.configured === false) {
      hint = t('online_not_configured', 'Serveur du classement non configuré.');
    } else if (s.enabled === false && selected.ranking_consent === true && !participationBlocked(s)) {
      hint = t('online_activation_pending', 'Pour terminer l’activation, acceptez les conditions et connectez Steam.');
      action = 'terms';
      label = t('online_conditions_label', 'Conditions du classement');
    }
    nextStep.hidden = !hint || migrationPending;
    if (stepHint.textContent !== hint) stepHint.textContent = hint;
    stepAction.hidden = !action;
    stepAction.dataset.action = action;
    stepAction.textContent = label;
    disableAll.hidden = !s || !s.enabled || participationBlocked(s);
    disableAll.querySelector('span').textContent = t('online_all_characters', 'Tous les personnages');
    disableAll.querySelector('button').textContent = t('online_disable_title', 'Désactiver la participation');
  }
  function updateParticipationNotice(s) {
    lastParticipationSettings = s;
    eventReview.hidden = !needsTermsReview(s);
    const blocked = participationBlocked(s);
    const selected = window.trackerSelectedCharacter;
    const individual = !!(s && s.enabled === true && selected && Object.prototype.hasOwnProperty.call(selected, 'ranking_consent') && selected.ranking_consent !== true);
    const message = participationNotice.querySelector('p[data-online]');
    message.dataset.online = individual ? 'character_select_ranking_question' : 'online_invitation_action';
    message.textContent = individual ? t('character_select_ranking_question', 'Autorisez-vous ce personnage à participer au classement ?') : t('online_invitation_action', 'Rejoignez le classement en ligne et comparez vos résultats avec les autres joueurs.');
    participationNotice.hidden = !s || blocked || (s.enabled !== false && !individual);
  }
  function openPicker() {
    if (window.trackerCharacterPicker) window.trackerCharacterPicker.open();
    else document.querySelector('.character-menu-trigger')?.click();
  }
  async function continueParticipation() {
    const [current, snapshot] = await Promise.all([settings(), refreshCharacterControls()]);
    if (!snapshot || participationBlocked(current) || document.querySelector('dialog[open]') ||
        !section.getClientRects().length) return;
    const selected = snapshot.selected;
    if (!selected) return openPicker();
    // Older local servers did not have a separate decision for each character.
    if (Object.hasOwn(selected, 'ranking_consent') && selected.ranking_consent !== true) {
      return openCharacterConsent(selected.id);
    }
    if (current.enabled === false) showDialog(false);
  }
  stepAction.addEventListener('click', () => {
    if (stepAction.dataset.action === 'pick') openPicker();
    else if (stepAction.dataset.action === 'terms') continueParticipation();
    else { settings(); refreshCharacterControls(); }
  });
  disableAll.querySelector('button').addEventListener('click', () => {
    if (enabled && !disableAll.hidden && !dialog.open) showDialog(true);
  });
  async function openParticipationNotice() {
    const menu = document.getElementById('menu_button_settings');
    if (!menu || document.querySelector('dialog[open]')) return;
    if (window.jQuery && window.jQuery('.settings-panel').is(':hidden')) menu.click();
    tab.click();
    await continueParticipation();
  }
  participationNotice.addEventListener('click', openParticipationNotice);
  participationNotice.addEventListener('keydown', event => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openParticipationNotice(); }
  });
  function renderSteamConnection() {
    const words = {connected:['online_steam_connected','Connecté'], disconnected:['online_steam_disconnected','Connexion requise'], checking:['online_steam_checking','Vérification…'], unavailable:['online_steam_status_unavailable','Indisponible']};
    const entry = words[steamConnection] || words.disconnected;
    steamState.textContent = enabled ? t(entry[0], entry[1]) : '—';
    steamState.dataset.state = enabled ? steamConnection : 'inactive';
    renderRecoveryStatus();
    steamLoginButton.hidden = !enabled || steamConnection === 'connected';
    steamLoginButton.disabled = steamConnection === 'checking';
    steamCheck.disabled = !steamCheck.checked && (!enabled || steamConnection !== 'connected');
    recoveryButton.disabled = !enabled;
    steamCheck.dispatchEvent(new Event('tracker-setting-render'));
  }
  Object.assign(fallbacks, {online_recovery_label:'Récupérer une installation', online_recovery_start:'Récupérer', online_conditions_label:'Conditions du classement', online_conditions_review:'Consulter', online_server_move_button:'Utiliser le serveur public', online_character_configure:'Choisir / modifier', character_select_ranking_question:'Autorisez-vous ce personnage à participer au classement ?', rich_data_label:'Partager les détails du personnage', observation_data_label:'Partager les rencontres Steam'});
  fallbacks.diagnostics_title = 'Diagnostic';
  fallbacks.online_diagnostic_copy = 'Copier le diagnostic';
  fallbacks.online_diagnostic_copied = 'Diagnostic copié. Faites Ctrl+V dans Steam.';
  fallbacks.online_diagnostic_manual = 'Copie automatique impossible. Faites Ctrl+C, puis Ctrl+V dans Steam.';
  fallbacks.online_diagnostic_unavailable = 'Diagnostic indisponible. Réessayez.';
  fallbacks.steam_observation_conflicts_notice = 'Certaines rencontres n’ont pas pu être synchronisées à cause d’identifiants en conflit. Elles restent conservées localement ; contactez l’assistance.';
  function translate() { document.querySelectorAll('[data-online]').forEach(n => n.textContent = t(n.dataset.online, fallbacks[n.dataset.online])); tab.title = t('online_title', fallbacks.online_title); tab.setAttribute('aria-label', tab.title); renderSteamConnection(); renderCharacterControls(); }
  document.addEventListener('ui-language-change', translate); translate();
  window.addEventListener('tracker-character-selection', () => {
    if (lastParticipationSettings) updateParticipationNotice(lastParticipationSettings);
    refreshCharacterControls();
  });
  refreshCharacterControls();
  const stateWords = {
    syncing:['online_syncing','Synchronisation du classement…'], success:['online_success','Classement synchronisé.'],
    offline:['online_offline','Synchronisation indisponible. Vos statistiques restent enregistrées localement.'],
    not_configured:['online_not_configured','Serveur du classement non configuré.'],
    profile_required:['online_profile_required','Récupérez et enregistrez votre profil de personnage avant la synchronisation au classement.'],
    server_changed:['online_server_changed','Cette connexion au classement est liée à un autre serveur. La synchronisation est suspendue et vos données sont conservées.'],
    server_move_required:['online_server_move_required','Une ancienne connexion utilise un autre serveur. Utilisez « Utiliser le serveur public » pour continuer sans la supprimer.'],
    partial_identity:['online_server_identity_incomplete','L’ancienne connexion est incomplète et reste conservée. Contactez l’assistance avant de changer de serveur.'],
    server_transition_blocked:['online_server_move_blocked','Arrêtez le suivi. Des données et autorisations restent liées à l’ancien serveur ; elles sont conservées. Contactez l’assistance pour effectuer la transition.'],
    fresh_consent_required:['online_server_consent_required','Acceptez de nouveau les conditions pour utiliser le classement public.'],
    invalid_statistics:['online_invalid_stats','Les statistiques ne peuvent pas être synchronisées.'],
    event_conflict:['online_event_conflict','Des événements ne peuvent pas être synchronisés. Les données restent locales ; contactez le support.'],
    event_consent_required:['leaderboard_participation_required','Pour voir les joueurs, activez la participation dans Configuration → Classement en ligne et acceptez les conditions.'],
    server_update_required:['online_server_update_required','Le serveur du classement doit être mis à jour pour recevoir les combats.'],
    baseline_wait:['online_baseline_wait','Les statistiques seront reprises à la fin du combat en cours.'],
    baseline_conflict:['online_baseline_conflict','Les statistiques du serveur sont plus élevées que les statistiques locales. Les données sont conservées ; contactez le support.'],
    character_sync_conflict:['character_sync_conflict','Les personnages du classement ne correspondent pas à cette installation. Les données sont conservées ; contactez le support.'],
    character_account_mismatch:['character_account_mismatch','Le personnage choisi ne correspond pas au compte Steam vérifié. La synchronisation est suspendue.'],
    legacy_remote_name_mismatch:['legacy_remote_name_mismatch','Le pseudo du classement ne correspond pas au personnage associé. La synchronisation est suspendue.'],
    legacy_remote_name_missing:['legacy_remote_name_missing','Le pseudo du classement ne peut pas être vérifié. La synchronisation est suspendue.'],
    character_selection_required:['character_selection_required','Choisissez un personnage avant de synchroniser le classement.'],
    character_recovery_error:['character_recovery_error','Le combat interrompu n’a pas pu être récupéré. Le suivi et la synchronisation sont suspendus pour préserver vos données.'],
    character_consent_required:['character_consent_required','Autorisez au moins un personnage à participer avant de synchroniser le classement.'],
    legacy_character_consent_required:['legacy_character_consent_required','Le service du classement doit être mis à jour pour synchroniser les autres personnages sans l’accord du personnage historique.'],
    character_consent_initialization_required:['character_consent_initialization_required','Impossible de vérifier les autorisations des personnages. Actualisez les personnages, puis réessayez.'],
    delete_pending:['online_delete_pending','Demande en attente : une nouvelle tentative sera effectuée au prochain démarrage.'],
    language_remove_pending:['online_delete_pending','Demande en attente : une nouvelle tentative sera effectuée au prochain démarrage.'],
    steam_cancel_pending:['online_delete_pending','Demande en attente : une nouvelle tentative sera effectuée au prochain démarrage.'],
    steam_remove_pending:['online_steam_remove_pending','Retrait du lien vers le profil Steam en attente de la prochaine synchronisation réussie.'],
    observation_withdrawal_pending:['observation_data_pending','Retrait en attente de confirmation par le serveur.'],
    observation_identity_in_use:['observation_identity_in_use','Pour changer d’installation, désactivez la participation au classement des personnages concernés sur l’ancienne installation et attendez la confirmation.'],
    steam_login_required:['online_steam_login_required','Connectez votre compte Steam pour participer au classement.'],
    restart_required:['online_restart_required','Redémarrez le tracker pour activer ce réglage.'],
    deleted:['online_deleted','Données retirées du classement.'], disabled:['online_disabled','Participation désactivée.']
  };
  let successMessageTimer, noticeFadeTimer, refreshCountdownTimer, syncNotice = '', rankingLoading = false, activeState = '';
  let noticeAllowed = true, noticeEpoch = 0;
  let initializationNoticeUntil = 0, initializationNoticeFading = false, initializationNoticeTimer, initializationWaitObserver;
  let serverCooldownUntil = 0, refreshNoticeUntil = 0;
  function updateServerCooldown(result) {
    if (result && Number.isFinite(result.retry_after_ms) && result.retry_after_ms >= 0) {
      serverCooldownUntil = Date.now() + result.retry_after_ms;
    }
  }
  function renderNotice() {
    if (initializationNoticeFading) return;
    const remaining = Math.max(0, Math.ceil((refreshNoticeUntil - Date.now()) / 1000));
    const countdown = remaining ? t('online_refresh_countdown', 'Prochaine actualisation dans {seconds} s.').replace('{seconds}', String(remaining)) : '';
    const initializing = Date.now() < initializationNoticeUntil;
    const value = initializing ? t('initialization_success', 'Initialisation terminée : les dossiers et les bases de données nécessaires sont prêts.') :
      (noticeAllowed ? (countdown || syncNotice || (rankingLoading ? t('leaderboard_loading', 'Chargement du classement…') : '')) : '');
    if (value) {
      clearTimeout(noticeFadeTimer);
      mainStatus.classList.remove('is-leaving');
      const showProfileAction = !initializing && activeState === 'profile_required' && !countdown && !!syncNotice;
      if (showProfileAction) {
        const label = t('profile_capture_start', 'Récupérer mon avatar');
        if (profileAction.textContent !== label) profileAction.textContent = label;
        if (profileAction.parentNode !== mainStatus || !mainStatus.firstChild || mainStatus.firstChild.nodeValue !== value + ' ') {
          mainStatus.replaceChildren(document.createTextNode(value + ' '), profileAction);
        }
      } else if (mainStatus.textContent !== value || mainStatus.contains(profileAction)) {
        mainStatus.textContent = value;
      }
    } else if (mainStatus.textContent && !mainStatus.classList.contains('is-leaving')) {
      mainStatus.classList.add('is-leaving');
      noticeFadeTimer = setTimeout(() => {
        mainStatus.textContent = '';
        mainStatus.classList.remove('is-leaving');
      }, 400);
    }
  }
  function showInitializationSuccess() {
    if (!window.pendingInitializationSuccess) return;
    if (document.querySelector('.sprit')) {
      if (!initializationWaitObserver) {
        initializationWaitObserver = new MutationObserver(() => {
          if (!document.querySelector('.sprit')) {
            initializationWaitObserver.disconnect();
            initializationWaitObserver = null;
            showInitializationSuccess();
          }
        });
        initializationWaitObserver.observe(document.body, {childList:true, subtree:true});
      }
      return;
    }
    window.pendingInitializationSuccess = false;
    clearTimeout(initializationNoticeTimer);
    clearTimeout(noticeFadeTimer);
    initializationNoticeFading = false;
    initializationNoticeUntil = Date.now() + 5000;
    renderNotice();
    initializationNoticeTimer = setTimeout(() => {
      initializationNoticeUntil = 0;
      initializationNoticeFading = true;
      mainStatus.classList.add('is-leaving');
      noticeFadeTimer = setTimeout(() => {
        mainStatus.textContent = '';
        mainStatus.classList.remove('is-leaving');
        initializationNoticeFading = false;
        renderNotice();
      }, 400);
    }, 5000);
  }
  window.addEventListener('tracker-initialization-success', showInitializationSuccess);
  showInitializationSuccess();
  function showRefreshCountdown(deadline, onComplete) {
    clearInterval(refreshCountdownTimer);
    refreshNoticeUntil = deadline;
    function tick() {
      if (Date.now() >= refreshNoticeUntil) {
        clearInterval(refreshCountdownTimer);
        refreshNoticeUntil = 0;
        if (onComplete) { onComplete(); return; }
      }
      renderNotice();
    }
    tick();
    if (refreshNoticeUntil) refreshCountdownTimer = setInterval(tick, 250);
  }
  function show(state) {
    activeState = state;
    clearTimeout(successMessageTimer);
    const entry = stateWords[state]; const value = entry ? t(entry[0], entry[1]) : '';
    syncNotice = noticeAllowed && (enabled || !['disabled', 'syncing', 'success'].includes(state)) ? value : '';
    renderNotice();
    if (state === 'success') successMessageTimer = setTimeout(() => {
      syncNotice = '';
      if (activeState === 'success') activeState = '';
      renderNotice();
    }, 2000);
  }
  async function call(path, options) {
    const r = await fetch('/online-leaderboard/' + path, options);
    if (!r.ok) {
      if (r.status === 404 || r.status === 405) throw Error('restart_required');
      const details = await r.json().catch(() => ({}));
      const error = Error(['not_configured', 'pending_events', 'active_match', 'pending_operations', 'invalid_data', 'tracking_running', 'fresh_consent_required', 'character_consent_initialization_required', 'steam_account_history_conflict', 'observation_withdrawal_pending', 'observation_identity_in_use', 'participation_disabled'].includes(details.error) ? details.error : 'request');
      error.diagnostic = details;
      throw error;
    }
    return r.json();
  }
  let steamDiagnostic = null;
  let loginRequested = false, recoveryInProgress = false;
  let loginCleanup = Promise.resolve();
  function recordSteamStatus(connected) {
    ++steamCheckGeneration;
    lastSteamCheckAt = Date.now();
    steamConnection = connected ? 'connected' : 'disconnected';
    renderSteamConnection();
  }
  function renderRecoveryStatus() {
    const status = dialog.querySelector('.online-recovery-status');
    status.hidden = !recoveryMode || !enabled || steamConnection !== 'connected';
    if (!status.hidden) status.textContent = t('online_steam_status_label', 'Compte Steam') + ' · ' + t('online_steam_connected', 'Connecté');
  }
  function renderSteamStepText(step) {
    renderRecoveryStatus();
    document.getElementById('online_dialog_title').textContent = recoveryMode || step.startsWith('recovery_')
      ? t('online_recovery_label', 'Récupérer une installation')
      : step === 'success' ? t('online_steam_connected', 'Connecté') : t('online_steam_waiting', 'Connexion à Steam');
    const messages = {
      ready: ['online_steam_login_required', 'Connectez votre compte Steam pour participer au classement.'],
      preparing: ['online_steam_preparing', 'Préparation de la connexion à Steam…'],
      waiting: ['online_steam_waiting_code', 'Terminez la connexion dans la fenêtre Steam, puis saisissez ici le code à 8 chiffres affiché sur la page.'],
      waiting_auto: ['online_steam_waiting_auto', 'Terminez la connexion dans la fenêtre Steam. Le tracker confirmera automatiquement.'],
      closed: ['online_steam_closed', 'La fenêtre Steam a été fermée avant la fin de la connexion.'],
      blocked: ['online_steam_blocked', 'Le navigateur a bloqué la fenêtre Steam. Autorisez les fenêtres pour le tracker, puis réessayez.'],
      offline: ['online_offline', 'Synchronisation indisponible. Vos statistiques restent enregistrées localement.'],
      not_configured: ['online_not_configured', 'Serveur du classement non configuré.'],
      restart_required: ['online_restart_required', 'Redémarrez le tracker pour activer ce réglage.'],
      success: ['steam_page_success', 'Votre compte Steam est connecté au tracker.'],
      code: ['online_steam_code_help', 'Saisissez le code affiché sur la page Steam pour confirmer la connexion.'],
      invalid_code: ['online_steam_code_invalid', 'Code invalide ou expiré. Vérifiez-le ou recommencez la connexion.'],
      steam_account_history_conflict: ['steam_account_history_conflict', 'Ce compte Steam ne correspond pas à celui lié aux rencontres. Les rencontres sont conservées. Utilisez le compte précédent ou contactez l’assistance.'],
      observation_withdrawal_pending: ['observation_data_pending', 'Retrait en attente de confirmation par le serveur.'],
      observation_identity_in_use: ['observation_identity_in_use', 'Pour changer d’installation, désactivez la participation au classement des personnages concernés sur l’ancienne installation et attendez la confirmation.'],
      recovery_choose: ['online_recovery_choose', 'Choisissez une ancienne installation. Son ancien accès sera désactivé ; son score déjà publié sera conservé.'],
      recovery_empty: ['online_recovery_empty', 'Aucune autre installation publiée n’a été trouvée pour ce compte Steam.'],
      recovery_done: ['online_recovery_done', 'Installation récupérée. Les événements en attente seront envoyés à la prochaine synchronisation.']
    };
    if (recoveryMode) {
      messages.waiting = messages.code = ['online_recovery_code', 'Pour confirmer la récupération, saisissez le code à 8 chiffres affiché dans la fenêtre Steam.'];
      messages.waiting_auto = messages.closed = ['online_recovery_verify', 'La récupération nécessite une nouvelle confirmation dans la fenêtre Steam.'];
      messages.preparing = ['online_steam_checking', 'Vérification…'];
    }
    const diagnosticBlock = document.getElementById('online_diagnostic');
    diagnosticBlock.hidden = true;
    diagnosticBlock.firstElementChild.textContent = '';
    const message = messages[step] || messages.offline;
    document.getElementById('online_dialog_text').textContent = t(message[0], message[1]);
    if (step === 'offline' && steamDiagnostic && ['credentials', 'status', 'login', 'confirmation', 'browser'].includes(steamDiagnostic.stage) && ['http', 'tls', 'timeout', 'dns', 'storage', 'network', 'other', 'browser'].includes(steamDiagnostic.reason)) {
      const stages = {credentials:'identifiants de l’installation', status:'état Steam', login:'démarrage de la connexion', confirmation:'confirmation', browser:'ouverture de la fenêtre'};
      const reasons = {http:'réponse du serveur', tls:'connexion sécurisée', timeout:'délai dépassé', dns:'résolution DNS', storage:'données locales', network:'connexion réseau', other:'erreur inconnue', browser:'fenêtre du navigateur indisponible'};
      const stage = t(['steam_diag_stage', steamDiagnostic.stage].join('_'), stages[steamDiagnostic.stage]);
      const reason = t(['steam_diag_reason', steamDiagnostic.reason].join('_'), reasons[steamDiagnostic.reason]);
      const code = Number.isInteger(steamDiagnostic.http_status) ? ' (HTTP ' + steamDiagnostic.http_status + ')' : '';
      const detail = t('steam_diag_detail', 'Étape : {stage}. Cause : {reason}{code}.').replace('{stage}', stage).replace('{reason}', reason).replace('{code}', code);
      document.getElementById('online_dialog_text').textContent += ' ' + detail + ' ' + (steamDiagnostic.log_saved ? t('steam_diag_log_saved', 'Détails enregistrés dans tracker-errors.log.') : t('steam_diag_log_failed', 'Le journal n’a pas pu être enregistré.'));
      if (typeof steamDiagnostic.diagnostic === 'string' && steamDiagnostic.diagnostic) {
        diagnosticBlock.firstElementChild.textContent = steamDiagnostic.diagnostic.slice(0, 2048);
        diagnosticBlock.hidden = false;
      }
    }
    const keep = document.getElementById('online_keep');
    keep.textContent = t('online_disable_title', 'Désactiver la participation');
    const cancel = document.getElementById('online_cancel'); cancel.textContent = t('online_cancel', 'Annuler');
    const input = document.getElementById('online_steam_code');
    const recoverySelect = document.getElementById('online_recovery_select');
    recoverySelect.setAttribute('aria-label', t('online_recovery_placeholder', 'Choisir une installation'));
    const placeholder = recoverySelect.querySelector('option[value=""]');
    if (placeholder) placeholder.textContent = t('online_recovery_placeholder', 'Choisir une installation');
    input.setAttribute('aria-label', t('online_steam_code_label', 'Code de confirmation Steam'));
    const accept = document.getElementById('online_accept');
    accept.textContent = ['success','recovery_empty','recovery_done'].includes(step) ? t('online_steam_finish', 'Terminer') : (step === 'recovery_choose' ? t('online_recovery_start', 'Récupérer') : (step === 'ready' ? t('online_steam_login', 'Connecter mon compte Steam') : (['waiting','code','invalid_code'].includes(step) ? t('online_steam_code_confirm', 'Confirmer') : t('online_steam_retry', 'Réessayer'))));
    if (step === 'waiting_auto' || step === 'preparing') accept.textContent = t('online_steam_checking', 'Vérification…');
  }
  function steamStep(step) {
    if (step === 'success' || step === 'recovery_done') loginRequested = false;
    document.getElementById('online_dialog_text').removeAttribute('tabindex');
    dialog.dataset.action = 'steam'; dialog.dataset.step = step;
    delete dialog.dataset.disabling;
    const keep = document.getElementById('online_keep');
    keep.hidden = step !== 'ready' || startedParticipation;
    const cancel = document.getElementById('online_cancel'); cancel.hidden = ['success','recovery_empty','recovery_done'].includes(step);
    const input = document.getElementById('online_steam_code'); input.hidden = !['waiting', 'code', 'invalid_code'].includes(step);
    const recoverySelect = document.getElementById('online_recovery_select'); recoverySelect.hidden = step !== 'recovery_choose';
    const accept = document.getElementById('online_accept'); accept.hidden = false;
    updateSteamAction();
    renderSteamStepText(step);
    if (!recoverySelect.hidden && dialog.open) recoverySelect.focus();
    if (cancel.hidden && dialog.open) accept.focus();
  }
  function updateSteamAction() {
    if (dialog.dataset.action !== 'steam') return;
    const input = document.getElementById('online_steam_code');
    const select = document.getElementById('online_recovery_select');
    document.getElementById('online_accept').disabled = ['preparing', 'waiting_auto'].includes(dialog.dataset.step)
      || (!input.hidden && !/^[0-9]{8}$/.test(input.value.trim())) || (!select.hidden && !select.value);
  }
  document.getElementById('online_steam_code').addEventListener('input', updateSteamAction);
  document.getElementById('online_recovery_select').addEventListener('change', updateSteamAction);
  async function refreshSteamConnection(force = false) {
    if (!enabled) { steamConnection = 'disconnected'; renderSteamConnection(); return; }
    if (!force && (steamConnection === 'checking' || (steamConnection !== 'unavailable' && Date.now() - lastSteamCheckAt < 10000))) return;
    const generation = ++steamCheckGeneration;
    lastSteamCheckAt = Date.now();
    if (steamConnection !== 'connected') { steamConnection = 'checking'; renderSteamConnection(); }
    try {
      const result = await call('steam-status?observe=1');
      if (generation !== steamCheckGeneration || !enabled) return;
      steamConnection = result.connected === true ? 'connected' : 'disconnected';
    } catch (error) {
      if (generation !== steamCheckGeneration || !enabled) return;
      if (error.message === 'participation_disabled') {
        steamConnection = 'disconnected'; renderSteamConnection();
        await settings();
        return;
      }
      steamConnection = 'unavailable';
    }
    renderSteamConnection();
  }
  async function connectSteam(popup) {
    const generation = ++loginGeneration; loginPopup = popup;
    steamDiagnostic = null;
    document.getElementById('online_steam_code').value = '';
    document.getElementById('online_recovery_select').replaceChildren();
    if (!popup) {
      fetch('/online-leaderboard/steam-browser-diagnostic', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({event:'popup_blocked'})}).catch(() => {});
      steamStep('blocked'); return;
    }
    steamStep('preparing');
    try {
      // A late cancellation must not clear the next Steam challenge.
      await loginCleanup;
      if (generation !== loginGeneration) return;
      let existing = null;
      try {
        existing = await call('steam-status?observe=1');
      } catch (error) {
        // A stale or unreadable credential can prevent the observation route
        // from succeeding. The explicit login route can safely recover it.
        if (['restart_required', 'not_configured', 'observation_withdrawal_pending', 'observation_identity_in_use', 'participation_disabled'].includes(error.message)) throw error;
      }
      if (existing && typeof existing.confirmation_pending !== 'boolean') throw Error('restart_required');
      if (generation !== loginGeneration) return;
      if (typeof existing?.connected === 'boolean') recordSteamStatus(existing.connected);
      if (existing && existing.connected && !recoveryMode) {
        try { popup.close(); } catch (_) {}
        startedParticipation = false; steamStep('success');
        if (existing.observation_only === true) await call('steam-status').catch(() => {});
        await sync();
        return;
      }
      loginRequested = true;
      const result = await call('steam-login', {method:'POST'});
      if (generation !== loginGeneration) return;
      steamStep(result.automatic === true ? 'waiting_auto' : 'waiting');
      // Older running backends do not forward the chosen language. The site
      // advertises support with a lang parameter in its signed return URL.
      const steamUrl = new URL(result.url);
      const callbackValue = steamUrl.searchParams.get('openid.return_to');
      if (callbackValue) {
        const callback = new URL(callbackValue);
        const language = window.uiCurrentLanguage ? window.uiCurrentLanguage() : 'fra';
        const known = ['fra','eng','deu','ita','spaes','spaar','por','pol','rus','jap','kor','chi','zht','tha','ara'];
        if (callback.searchParams.has('lang')) {
          callback.searchParams.set('lang', languageAllowed && known.includes(language) ? language : 'browser');
          steamUrl.searchParams.set('openid.return_to', callback.toString());
        }
      }
      try { popup.location.href = steamUrl.toString(); }
      catch (error) { error.browserPopupFailure = true; throw error; }
      for (let attempt = 0; attempt < 200; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        if (generation !== loginGeneration) return;
        const state = await call('steam-status?observe=1');
        if (generation !== loginGeneration) return;
        if (typeof state.confirmation_pending !== 'boolean') throw Error('restart_required');
        if (state.confirmation_pending === true) {
          if (result.automatic === true) {
            await call('steam-auto-confirm', {method:'POST'});
            if (generation !== loginGeneration) return;
            await finishSteamLogin();
          } else { steamStep('code'); document.getElementById('online_steam_code').focus(); }
          return;
        }
        if (state.connected && !recoveryMode) {
          recordSteamStatus(true); startedParticipation = false;
          steamStep('success');
          if (state.observation_only === true) await call('steam-status').catch(() => {});
          await sync();
          return;
        }
        if (popup.closed) {
          // Recovery requires a fresh confirmation even for a linked account.
          // Closing that window says nothing about the existing Steam link.
          if (typeof state.connected === 'boolean') recordSteamStatus(state.connected);
          break;
        }
      }
      if (generation === loginGeneration) steamStep('closed');
    } catch (error) {
      if (generation !== loginGeneration) return;
      try { popup.close(); } catch (_) {}
      if (error.message === 'participation_disabled') {
        await handleParticipationDisabled();
        return;
      }
      if (!recoveryMode) { steamConnection = 'unavailable'; renderSteamConnection(); }
      if (['steam_account_history_conflict', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message)) { steamStep(error.message); return; }
      steamDiagnostic = error.diagnostic || null;
      if (!steamDiagnostic && !['restart_required', 'not_configured'].includes(error.message)) {
        try {
          const report = await fetch('/online-leaderboard/steam-browser-diagnostic', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({event:error.browserPopupFailure ? 'popup_failed' : 'client_error'})});
          steamDiagnostic = await report.json();
        } catch (_) {}
        if (generation !== loginGeneration) return;
      }
      steamStep(error.message === 'restart_required' || error.message === 'not_configured' ? error.message : 'offline');
    }
  }
  function needsTermsReview(s) {
    return !!s && s.enabled === true && !participationBlocked(s) &&
      (s.event_consent_pending === true || s.language_consent_pending === true);
  }
  function settingsNotice(s, showCompleted) {
    if (s.partial_identity) return 'partial_identity';
    if (s.transition_blocked) return 'server_transition_blocked';
    if (s.migration_available) return 'server_move_required';
    if (s.server_consent_required) return 'fresh_consent_required';
    if (enabled && s.configured === false) return 'not_configured';
    if (s.steam_remove_pending && s.state !== 'syncing') return 'steam_remove_pending';
    return !showCompleted && s.state === 'success' ? '' : s.state;
  }
  async function settings(showCompleted = true) {
    const generation = ++settingsGeneration;
    try {
      const s = await call('settings');
      if (generation !== settingsGeneration) return null;
      if (Number.isInteger(s.steam_observation_conflicts) && s.steam_observation_conflicts >= 0) {
        observationConflictNotice.hidden = s.steam_observation_conflicts === 0;
      }
      updateParticipationNotice(s);
      updateServerCooldown(s);
      transitionNonce = typeof s.transition_nonce === 'string' ? s.transition_nonce : '';
      serverMove.hidden = s.migration_available !== true;
      serverConsentReview.hidden = s.server_consent_required !== true || s.transition_blocked === true;
      pending = s.state === 'delete_pending';
      enabled = s.enabled === true && !pending;
      setRankingParticipation(enabled && s.server_consent_required !== true);
      supportsObservation = s.steam_status_observe === true;
      if (typeof s.language_shared === 'boolean') languageAllowed = s.language_shared;
      steamCheck.checked = s.steam_consent === true;
      renderCharacterControls();
      if (enabled && s.configured !== false && supportsObservation && s.server_consent_required !== true) refreshSteamConnection();
      else {
        ++steamCheckGeneration;
        if (!enabled) steamConnection = 'disconnected';
        else if (s.configured === false || s.server_consent_required === true) steamConnection = 'unavailable';
        else if (s.state === 'success') steamConnection = 'connected';
        else if (steamConnection === 'checking') steamConnection = 'unavailable';
        renderSteamConnection();
      }
      show(settingsNotice(s, showCompleted));
      return s;
    } catch (_) {
      if (generation === settingsGeneration) {
        updateParticipationNotice(null);
        renderCharacterControls();
      }
      return null;
    }
  }
  async function handleParticipationDisabled() {
    ++loginGeneration; ++steamCheckGeneration;
    startedParticipation = false; recoveryMode = false; loginRequested = false; loginPopup = null;
    enabled = false; setRankingParticipation(false);
    steamConnection = 'disconnected'; renderSteamConnection();
    if (dialog.open) dialog.close();
    show('disabled');
    await settings();
  }
  async function watchSync(s) {
    show(s.state);
    while (s.state === 'syncing') { await new Promise(resolve => { timer = setTimeout(resolve, 1000); }); s = await call('status'); show(s.state); }
    await settings();
    return s;
  }
  const syncCooldownKey = 'tracker.leaderboard.last-sync-at';
  let lastSyncAttempt = 0;
  async function requestSyncWithCooldown() {
    const request = async () => {
      const now = Date.now();
      let previous = lastSyncAttempt <= now ? lastSyncAttempt : 0;
      try {
        const stored = Number(localStorage.getItem(syncCooldownKey));
        if (Number.isFinite(stored) && stored <= now) previous = Math.max(previous, stored);
      } catch (_) { /* Continue with the per-tab cooldown if storage is unavailable. */ }
      if (previous > 0 && now - previous < 10000) return {state:'rate_limited', retry_after_ms:10000 - (now - previous)};
      lastSyncAttempt = now;
      try { localStorage.setItem(syncCooldownKey, String(now)); } catch (_) { /* Per-tab fallback. */ }
      const result = await call('sync', {method:'POST'});
      updateServerCooldown(result);
      if (result.state === 'rate_limited') {
        lastSyncAttempt = previous;
        try {
          if (previous > 0) localStorage.setItem(syncCooldownKey, String(previous));
          else localStorage.removeItem(syncCooldownKey);
        } catch (_) { /* Per-tab fallback. */ }
      }
      return result;
    };
    if (navigator.locks && navigator.locks.request) return navigator.locks.request('tracker-leaderboard-sync', request);
    return request();
  }
  async function sync(showOnStart = false, waitForExisting = false) {
    if (migrationPending) return {state:'legacy_local_migration_pending'};
    if (busy) {
      if (!waitForExisting) return {state:'busy'};
      try { return await watchSync({state:'syncing'}); }
      catch (_) { show('offline'); return {state:'offline'}; }
    }
    busy = true;
    const epoch = noticeEpoch;
    try {
      const s = pending ? await call('sync', {method:'POST'}) : await requestSyncWithCooldown();
      if (s.state !== 'rate_limited') {
        if (showOnStart && epoch === noticeEpoch) noticeAllowed = true;
        return await watchSync(s);
      }
      return s;
    } catch (_) {
      if (showOnStart && epoch === noticeEpoch) noticeAllowed = true;
      show('offline');
      return {state:'offline'};
    } finally { busy = false; }
  }
  function renderConsentText(disabling) {
    document.getElementById('online_dialog_title').textContent = disabling ? t('online_disable_title','Désactiver la participation') : t('online_consent_title','Participer au classement');
    document.getElementById('online_cancel').textContent = t('online_cancel','Annuler');
    document.getElementById('online_keep').textContent = t('online_keep','Conserver les données');
    document.getElementById('online_accept').textContent = disabling ? t('online_remove','Retirer les données') : t('online_accept','J’accepte');
    const text = document.getElementById('online_dialog_text');
    if (disabling) {
      text.textContent = t('online_disable_text','Souhaitez-vous conserver vos données déjà publiées dans le classement ou demander leur suppression ? La suppression sera réessayée si le serveur est indisponible.');
      return;
    }
    // Keep the user's place and expanded sections when switching language.
    if (!text.querySelector('[data-terms]')) {
      text.innerHTML = `
        <p data-terms="summary"></p>
        <p data-terms="steam"></p>
        <p data-terms="domain" hidden></p>
        <details><summary data-terms="conditions"></summary>
          <p data-terms="profile"></p><p data-terms="events"></p><p data-terms="history"></p>
          <p data-terms="presence"></p><p data-terms="privacy"></p>
        </details>
        <details><summary data-terms="sharing"></summary>
          <p data-terms="character"></p><p data-terms="encounters"></p>
        </details>
        <p data-terms="moderation"></p>`;
    }
    const field = name => text.querySelector('[data-terms="' + name + '"]');
    field('summary').textContent = t('online_consent_summary', 'Votre pseudo, votre niveau, votre avatar et la langue du jeu pourront être publics. Le classement utilise vos statistiques actuelles et les résultats des combats à venir.');
    field('profile').textContent = t('online_consent_text','La participation au classement PvP est facultative. Si vous acceptez, votre pseudo, votre niveau, votre avatar et la langue de jeu sélectionnée sont envoyés au serveur et peuvent être publiés. Un drapeau représente la langue, pas la nationalité. Vous pouvez arrêter de participer à tout moment.');
    field('steam').textContent = t('online_steam_login_required', 'Connectez votre compte Steam pour participer au classement.') + ' ' + t('online_steam_identity_consent', 'Le serveur conserve votre identifiant Steam vérifié. La publication du lien vers votre profil Steam est facultative.');
    field('events').textContent = t('online_event_notice', 'Les débuts et résultats des combats, leur mode et leur date sont envoyés au serveur pour calculer le classement. Les anciens scores déjà publiés ne sont pas vérifiés. Les événements sont conservés jusqu’au retrait du profil.');
    field('history').textContent = t('online_event_new_only', 'Les statistiques locales existantes seront aussi envoyées au classement. Les nouveaux combats seront ensuite synchronisés.');
    if (document.body.dataset.storeBuild === 'true') {
      field('domain').hidden = false;
      field('domain').textContent = t('online_server_consent_domain', 'Le classement public est hébergé sur https://eldenringpvp.com.');
    }
    field('conditions').textContent = t('online_conditions_label', 'Conditions du classement');
    field('presence').textContent = t('online_presence_notice', 'Pour les participants, le classement peut afficher publiquement que leur tracker a été actif récemment.');
    field('privacy').textContent = t('tracker_member_privacy', 'Si vous participez au classement et activez cette option, les SteamID des joueurs connectés sont envoyés au serveur pour être comparés aux comptes Steam vérifiés des participants, même si leur profil n’est pas partagé. Désactiver le partage de profil continue de masquer votre lien Steam public.');
    field('sharing').textContent = t('online_sharing_details', 'Données du personnage et des rencontres');
    field('character').textContent = t('rich_data_details', 'Avec votre accord, le serveur reçoit pour ce personnage sa classe de départ, son niveau, l’identifiant de son arme et son temps de jeu, ainsi que la version et le type de compilation du tracker. Ces informations pourront servir aux futures fonctionnalités du site.');
    field('encounters').textContent = t('observation_data_details', 'Avec votre accord pour ce personnage, le site pourra publier les SteamID et pseudos des joueurs rencontrés, leurs rôles, événements et résultats, l’hôte, la date, la durée et le ping moyen disponibles. Leurs noms en jeu et pays estimés disponibles peuvent aussi être publiés.') + ' ' + t('observation_data_future_only', 'Seules les nouvelles rencontres observées après votre accord pourront être envoyées. Les rencontres antérieures ne seront pas envoyées rétroactivement.');
    field('moderation').textContent = t('online_player_content_risk', 'Les pseudonymes et avatars sont fournis par les joueurs. Malgré une modération manuelle, des contenus choquants ou inappropriés peuvent apparaître. La nudité et la violence explicite sont interdites ; signale tout contenu sur Discord.');
  }
  function showDialog(disabling, revalidate = false) {
    if (migrationPending || dialog.open || characterDialog.open) return;
    startedParticipation = false;
    recoveryMode = false;
    renderRecoveryStatus();
    delete dialog.dataset.step;
    dialog.dataset.action = revalidate ? 'revalidate' : 'participation';
    dialog.dataset.disabling = disabling ? '1' : '0';
    document.getElementById('online_diagnostic').hidden = true;
    document.querySelector('#online_diagnostic code').textContent = '';
    document.getElementById('online_steam_code').hidden = true;
    document.getElementById('online_steam_code').value = '';
    document.getElementById('online_recovery_select').hidden = true;
    const cancel = document.getElementById('online_cancel'); cancel.hidden = false;
    const keep = document.getElementById('online_keep'); keep.hidden = !disabling;
    const accept = document.getElementById('online_accept'); accept.hidden = false; accept.disabled = false;
    const text = document.getElementById('online_dialog_text');
    text.replaceChildren();
    text.tabIndex = 0;
    renderConsentText(disabling);
    dialog.dataset.transitionNonce = transitionNonce;
    dialog.dataset.reviewEvents = String(revalidate && lastParticipationSettings?.event_consent_pending === true);
    dialog.dataset.reviewLanguage = String(revalidate && lastParticipationSettings?.language_consent_pending === true);
    dialog.showModal();
    text.scrollTop = 0;
    dialog.scrollTop = 0;
  }
  serverMove.querySelector('button').addEventListener('click', async event => {
    const button = event.currentTarget;
    const confirmed = await window.uiConfirm({
      section:'ranking',
      title:() => t('online_server_move_button', 'Utiliser le serveur public'),
      message:() => 'https://eldenringpvp.com\n\n' + t('online_server_move_confirm', 'L’ancienne connexion restera sur ce PC. Les statistiques locales restent intactes ; les anciens combats ne seront pas transférés. Vous devrez accepter les conditions et reconnecter Steam. Continuer ?')
    });
    if (!confirmed || serverMove.hidden || button.disabled || migrationPending) return;
    button.disabled = true; serverMoveNotice.hidden = true;
    try {
      const result = await call('migrate-server', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({confirm:true})});
      if (!result || result.ok !== true) throw Error('request');
      await settings();
      serverMoveNotice.dataset.i18n = 'online_server_move_done'; serverMoveNotice.dataset.i18nFr = 'Ancienne connexion conservée. Activez la participation, acceptez les conditions et reconnectez Steam.';
    } catch (_) {
      serverMoveNotice.dataset.i18n = 'online_server_move_blocked'; serverMoveNotice.dataset.i18nFr = 'Arrêtez le suivi. Des données et autorisations restent liées à l’ancien serveur ; elles sont conservées. Contactez l’assistance pour effectuer la transition.';
    } finally {
      serverMoveNotice.textContent = t(serverMoveNotice.dataset.i18n, serverMoveNotice.dataset.i18nFr); serverMoveNotice.hidden = false;
      button.disabled = false;
    }
  });
  eventReview.querySelector('button').addEventListener('click', () => showDialog(false, true));
  serverConsentReview.querySelector('button').addEventListener('click', () => showDialog(false));
  check.addEventListener('change', async () => {
    const selectedId = characterSnapshot && characterSnapshot.selected && characterSnapshot.selected.id;
    renderCharacterControls();
    if (selectedId) await openCharacterConsent(selectedId);
  });
  recoveryButton.addEventListener('click', () => {
    if (!enabled || dialog.open || characterDialog.open) return;
    startedParticipation = false; recoveryMode = true;
    connectSteam(window.open('', '_blank'));
    dialog.showModal();
  });
  steamLoginButton.addEventListener('click', () => {
    if (!enabled || steamConnection === 'connected' || dialog.open) return;
    startedParticipation = false; recoveryMode = false;
    dialog.showModal();
    connectSteam(window.open('', '_blank'));
  });
  steamCheck.addEventListener('change', async () => {
    const desired = steamCheck.checked; steamCheck.disabled = true;
    try {
      const response = await fetch('/online-leaderboard/steam-consent', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({consent:desired})});
      if (!response.ok) {
        if (response.status === 404 || response.status === 405) throw Error('restart_required');
        const error = await response.json().catch(() => ({}));
        throw Error(error.error || 'offline');
      }
      const result = await response.json();
      noticeAllowed = true;
      show(result.steam_remove_pending ? 'steam_remove_pending' : '');
    } catch (error) {
      steamCheck.checked = !desired;
      noticeAllowed = true;
      show(error.message === 'restart_required' ? 'restart_required' : error.message === 'steam_login_required' ? 'steam_login_required' : 'offline');
    } finally { renderSteamConnection(); }
  });
  async function cancelDialog() {
    if (!dialog.open || recoveryInProgress) return;
    if (dialog.dataset.action !== 'steam') { dialog.close(); return; }
    const recovering = recoveryMode;
    const shouldDisable = !recovering && startedParticipation;
    const generation = ++loginGeneration;
    recoveryMode = false;
    startedParticipation = false;
    if (loginPopup) { try { loginPopup.close(); } catch (_) {} loginPopup = null; }
    document.getElementById('online_steam_code').value = '';
    document.getElementById('online_recovery_select').replaceChildren();
    dialog.close();
    if (!shouldDisable) {
      if (loginRequested) {
        loginRequested = false;
        loginCleanup = call('steam-cancel', {method:'POST'}).catch(() => {});
        await loginCleanup;
      }
      if (recovering && generation === loginGeneration && enabled) await refreshSteamConnection(true);
      return;
    }
    loginRequested = false;
    ++settingsGeneration;
    try {
      const s = await call('settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled:false, remove:false})});
      updateParticipationNotice(s);
      enabled = s.enabled; setRankingParticipation(enabled === true && s.server_consent_required !== true); ++steamCheckGeneration; steamConnection = 'disconnected'; renderSteamConnection();
      renderCharacterControls(); show(s.state);
    } catch (_) { show('offline'); }
  }
  document.getElementById('online_cancel').onclick = cancelDialog;
  dialog.addEventListener('cancel', event => { event.preventDefault(); cancelDialog(); });
  async function choose(remove, popup) {
    const turnOn = dialog.dataset.disabling !== '1';
    if (turnOn) { startedParticipation = true; loginPopup = popup; steamStep('preparing'); } else dialog.close();
    noticeAllowed = true;
    const generation = ++loginGeneration;
    ++settingsGeneration;
    try {
      const s = await call('settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled:turnOn, consent:turnOn, language_consent:turnOn, event_consent:turnOn, remove:remove, transition_nonce:dialog.dataset.transitionNonce || ''})});
      if (turnOn && generation !== loginGeneration) {
        if (popup) popup.close();
        await call('settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled:false, remove:false})}).catch(() => {});
        await settings();
        return;
      }
      updateParticipationNotice(s);
      transitionNonce = typeof s.transition_nonce === 'string' ? s.transition_nonce : '';
      serverConsentReview.hidden = s.server_consent_required !== true;
      enabled = s.enabled;
      setRankingParticipation(enabled === true && s.server_consent_required !== true);
      if (turnOn) languageAllowed = true;
      else if (typeof s.language_shared === 'boolean') languageAllowed = s.language_shared;
      pending = s.state === 'delete_pending';
      steamCheck.checked = s.steam_consent === true;
      renderSteamConnection();
      renderCharacterControls();
      show(s.state);
      if (turnOn) connectSteam(popup); else if (remove) sync();
    } catch (error) { if (popup) popup.close(); if (['pending_events', 'active_match', 'pending_operations', 'invalid_data', 'tracking_running'].includes(error.message)) { dialog.close(); noticeAllowed = true; show('server_transition_blocked'); } else if (['character_consent_initialization_required', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message)) { dialog.close(); noticeAllowed = true; show(error.message); } else if (error.message === 'fresh_consent_required') { dialog.close(); await settings(); } else if (turnOn && generation === loginGeneration) steamStep(error.message === 'not_configured' ? 'not_configured' : 'offline'); else show(pending ? 'delete_pending' : 'offline'); }
  }
  async function confirmExistingConsent() {
    const reviewEvents = dialog.dataset.reviewEvents === 'true';
    const reviewLanguage = dialog.dataset.reviewLanguage === 'true';
    dialog.close();
    const reviewButton = eventReview.querySelector('button');
    reviewButton.disabled = true;
    try {
      // Another tab may already have answered one of the questions. Never
      // turn language sharing back on when only event consent was pending.
      const current = await settings(false);
      if (!needsTermsReview(current)) return;
      const agree = key => call(key, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({consent:true})});
      if (reviewEvents && current.event_consent_pending === true) await agree('event-consent');
      if (reviewLanguage && current.language_consent_pending === true) await agree('language-consent');
      const updated = await settings();
      if (updated?.enabled && !needsTermsReview(updated)) sync();
    } catch (_) {
      await settings(false);
      noticeAllowed = true;
      show('offline');
    } finally { reviewButton.disabled = false; }
  }
  document.getElementById('online_keep').onclick = () => { if (dialog.dataset.action === 'steam') { dialog.close(); showDialog(true); } else choose(false); };
  document.getElementById('online_accept').onclick = () => {
    if (dialog.dataset.action === 'revalidate') return confirmExistingConsent();
    if (dialog.dataset.action === 'steam') {
      if (['success','recovery_empty','recovery_done'].includes(dialog.dataset.step)) return cancelDialog();
      if (dialog.dataset.step === 'recovery_choose') return recoverInstallation();
      if (['waiting','code','invalid_code'].includes(dialog.dataset.step)) return confirmSteamCode();
      return connectSteam(window.open('', '_blank'));
    }
    const disabling = dialog.dataset.disabling === '1';
    const popup = disabling ? null : window.open('', '_blank');
    choose(disabling, popup);
  };

  async function finishSteamLogin() {
    const generation = ++loginGeneration;
    recordSteamStatus(true); startedParticipation = false;
    if (loginPopup) { try { loginPopup.close(); } catch (_) {} loginPopup = null; }
    document.getElementById('online_steam_code').value = '';
    if (recoveryMode) {
      steamStep('preparing');
      let result;
      try { result = await call('steam-recovery'); }
      catch (error) {
        if (generation === loginGeneration) steamStep(['observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message) ? error.message : 'offline');
        return;
      }
      if (generation !== loginGeneration) return;
      const select = document.getElementById('online_recovery_select'); select.replaceChildren();
      const placeholder = document.createElement('option'); placeholder.value = ''; placeholder.textContent = t('online_recovery_placeholder', 'Choisir une installation'); select.appendChild(placeholder);
      (result.installations || []).forEach(item => { const option = document.createElement('option'); option.value = item.uuid; option.textContent = item.name + ' · ' + (item.updated_at || ''); select.appendChild(option); });
      steamStep(result.installations && result.installations.length ? 'recovery_choose' : 'recovery_empty');
    } else { steamStep('success'); await sync(); }
  }

  async function confirmSteamCode() {
    const generation = loginGeneration;
    const input = document.getElementById('online_steam_code');
    const accept = document.getElementById('online_accept');
    accept.disabled = true;
    try {
      const response = await fetch('/online-leaderboard/steam-confirm', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:input.value.trim()})});
      if (generation !== loginGeneration) return;
      if (!response.ok) {
        const details = await response.json().catch(() => ({}));
        if (generation !== loginGeneration) return;
        if (details.error === 'participation_disabled') { await handleParticipationDisabled(); return; }
        steamStep(['steam_account_history_conflict', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(details.error) ? details.error : response.status === 400 ? 'invalid_code' : 'offline');
        return;
      }
      await finishSteamLogin();
    } catch (error) {
      if (generation === loginGeneration) steamStep(['observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message) ? error.message : 'offline');
    }
  }

  async function recoverInstallation() {
    const select = document.getElementById('online_recovery_select');
    if (recoveryInProgress || !select.value) { select.focus(); return; }
    recoveryInProgress = true;
    select.disabled = document.getElementById('online_cancel').disabled = true;
    const accept = document.getElementById('online_accept'); accept.disabled = true;
    try {
      await call('steam-recovery', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({uuid:select.value})});
      steamStep('recovery_done');
    } catch (error) { steamStep(['observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message) ? error.message : 'offline'); }
    finally {
      recoveryInProgress = false;
      select.disabled = document.getElementById('online_cancel').disabled = false;
    }
  }

  // Search, ordering and pagination run on the server.
  const rankingTab = document.getElementById('menu_button_multi');
  const rankingActive = () => rankingTab.classList.contains('active');
  const rankingFreshness = 5 * 60 * 1000;
  const rankingStatus = document.getElementById('leaderboard_status');
  const rankingRefresh = document.getElementById('leaderboard_refresh');
  const rankingTable = document.getElementById('table_multi');
  function updateNameHeadingTooltip() {
    const heading = rankingTable && rankingTable.querySelector('thead th.tb-3');
    if (heading) heading.title = heading.textContent.trim();
  }
  document.addEventListener('ui-language-change', updateNameHeadingTooltip);
  document.addEventListener('ui-language-change', () => {
    const label = t('leaderboard_tracker_active', 'Tracker actif récemment');
    if (rankingTable) rankingTable.querySelectorAll('.leaderboard-active-indicator').forEach(indicator => {
      indicator.title = label;
      indicator.setAttribute('aria-label', label);
    });
  });
  updateNameHeadingTooltip();
  const playerDialog = document.getElementById('leaderboard_player_dialog');
  const scoreCell = playerDialog?.querySelector('[data-player-stat="score"]')?.parentElement;
  if (scoreCell) playerDialog.querySelector('.leaderboard-player-meta')?.append(scoreCell);
  const playerGrid = playerDialog?.querySelector('.leaderboard-player-grid');
  if (playerGrid) {
    // Keep the original labelled values and help controls in cached templates.
    const results = document.createElement('section');
    results.className = 'player-results';
    const streaks = document.createElement('section');
    streaks.className = 'player-streaks';
    const details = document.createElement('details');
    details.className = 'player-incidents';
    details.innerHTML = '<summary data-i18n="stats_details" data-i18n-fr="Détails des combats"></summary><div></div>';
    for (const stat of ['rate','fights','victories','defeats','draws','win-streak','loss-streak']) {
      const cell = playerGrid.querySelector('[data-player-stat="' + stat + '"]')?.parentElement;
      if (cell) (stat.endsWith('-streak') ? streaks : results).append(cell);
    }
    results.insertAdjacentHTML('beforeend', '<div class="player-distribution" aria-hidden="true"><i></i><i></i><i></i></div>');
    details.lastElementChild.append(...playerGrid.children);
    playerGrid.append(results, streaks, details);
  }
  function outcomeCounts(stats, mode) {
    return [stats.victory, stats.defeat, mode === 'Arena' ? stats.egality : 0].map(value =>
      typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value);
  }
  function outcomeTotal(counts) {
    if (!counts.every(n => Number.isSafeInteger(n) && n >= 0)) return null;
    const total = counts[0] + counts[1] + counts[2];
    return Number.isSafeInteger(total) ? total : null;
  }
  function playerWinRate(stats, counts) {
    const raw = stats.ratio;
    const rate = typeof raw === 'string' && raw.trim() ? Number(raw.replace(',', '.')) : raw;
    if (Number.isFinite(rate) && rate >= 0 && rate <= 100) return rate;
    const total = outcomeTotal(counts);
    return total ? 100 * counts[0] / total : null;
  }
  function formatWinRate(rate) {
    return rate == null ? '—' : rate.toLocaleString(document.documentElement.lang || 'fr', {maximumFractionDigits:2}) + ' %';
  }
  function paintDistribution(stripe, counts) {
    stripe.hidden = !outcomeTotal(counts);
    counts.forEach((value,i) => { stripe.children[i].style.flexGrow = String(stripe.hidden ? 0 : value); });
  }
  function renderPlayerResults(counts, rate) {
    if (!playerGrid) return;
    playerDialog.dataset.mode = rankingMode;
    playerGrid.style.setProperty('--player-rate', (rate ?? 0) + '%');
    const draw = playerGrid.querySelector('[data-player-stat="draws"]');
    if (draw) draw.parentElement.hidden = rankingMode !== 'Arena';
    paintDistribution(playerGrid.querySelector('.player-distribution'), counts);
    const details = playerGrid.querySelector('.player-incidents');
    details.querySelector('summary').textContent = t('stats_details', 'Détails des combats');
    if (!playerDialog.open) details.open = true;
  }
  const profileLinks = document.createElement('div');
  profileLinks.className = 'leaderboard-profile-links';
  const steamLink = document.createElement('a');
  steamLink.className = 'leaderboard-steam-link';
  const websiteLink = document.createElement('a');
  websiteLink.className = 'leaderboard-website-link';
  for (const link of [steamLink, websiteLink]) {
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    profileLinks.appendChild(link);
  }
  const steamUnavailable = document.createElement('p');
  steamUnavailable.className = 'leaderboard-steam-unavailable';
  playerDialog?.querySelector('.leaderboard-player-heading')?.append(profileLinks, steamUnavailable);

  function translateProfileLinks() {
    steamLink.textContent = t('player_steam_profile_button', 'Profil Steam');
    websiteLink.textContent = t('player_website_profile_button', 'Page du joueur');
    steamUnavailable.textContent = t('leaderboard_steam_not_shared', 'Ce participant n’a pas partagé son profil Steam.');
  }
  document.addEventListener('ui-language-change', translateProfileLinks);

  function updateProfileLinks(steamId) {
    const shared = typeof steamId === 'string' && /^\d{17}$/.test(steamId)
      && steamId >= '76561197960265729' && steamId <= '76561202255233023';
    profileLinks.hidden = !shared;
    steamUnavailable.hidden = shared;
    if (shared) {
      steamLink.href = 'https://steamcommunity.com/profiles/' + steamId;
      websiteLink.href = '/players/steam/' + steamId + '/website';
    } else {
      steamLink.removeAttribute('href');
      websiteLink.removeAttribute('href');
    }
  }

  const rankingHeader = document.querySelector('.leaderboard-shell .leaderboard-header');
  const rankingMigrationNotice = document.createElement('p');
  rankingMigrationNotice.className = 'online-local-migration-notice';
  rankingMigrationNotice.dataset.online = 'legacy_local_migration_pending';
  rankingMigrationNotice.setAttribute('role', 'status');
  rankingMigrationNotice.hidden = true;
  if (rankingHeader) rankingHeader.after(rankingMigrationNotice);
  const rankingHeading = rankingHeader && rankingHeader.querySelector('.leaderboard-eyebrow');
  const rankingIntro = rankingHeader && rankingHeader.querySelector('.leaderboard-intro');
  const rankingContent = document.getElementById('leaderboard_content');
  let rankingRequest = 0, rankingPlayers = new Map(), selectedRank = null, rankingStatusKey = '', rankingMode = 'Arena', rankingLastResponseAt = 0, rankingPresenceTimer;
  const rankingSummary = document.createElement('section');
  rankingSummary.className = 'leaderboard-summary';
  rankingSummary.hidden = true;
  rankingSummary.setAttribute('aria-live', 'polite');
  rankingContent?.before(rankingSummary);
  let summaryRequest = null;
  // Keep the full default order per mode. A search or a different sort lives
  // only as long as that view, and only the visible page is rendered.
  const preparedRankings = new Map();
  let startupRanking = null, rankingVisited = false, nextRankingDraw = '';
  let preloadQueue = null;
  // Player-provided content is available only while participation is accepted.
  let rankingContentVisible = false;
  if (rankingContent) rankingContent.hidden = false;
  let refreshPending = false, rankingFetchPending = false, openingSync, openingRetryTimer;
  function updateRefreshButton() {
    if (rankingRefresh) rankingRefresh.disabled = !rankingContentVisible || refreshPending || rankingFetchPending || !!openingSync;
  }
  function setRankingParticipation(allowed) {
    allowed = allowed && !migrationPending;
    const changed = rankingContentVisible !== allowed;
    rankingContentVisible = allowed;
    updateRefreshButton();
    if (!allowed) {
      preloadQueue = null;
      for (const entry of preparedRankings.values()) entry.controller.abort();
      preparedRankings.clear();
      startupRanking = null;
      clearRankingSummary();
      ++rankingRequest; rankingFetchPending = false; rankingPlayers.clear(); selectedRank = null;
      if (playerDialog) {
        if (playerDialog.open) playerDialog.close();
        const name = document.getElementById('leaderboard_player_name'); if (name) name.textContent = '';
        const avatar = document.getElementById('leaderboard_player_avatar'); if (avatar) { avatar.removeAttribute('src'); avatar.hidden = true; }
        playerDialog.querySelectorAll('[data-player-stat], #leaderboard_player_rank, #leaderboard_player_level').forEach(node => { node.textContent = '—'; });
        updateProfileLinks(null);
      }
      if (changed) { const table = currentTable(); if (table) table.clear().draw(); }
      rankingMessage('leaderboard_participation_required', 'Pour voir les joueurs, activez la participation dans Configuration → Classement en ligne et acceptez les conditions.');
    } else {
      rankingMessage('', '');
      if (changed && rankingActive()) loadRanking();
    }
  }
  updateRefreshButton();
  const rankingModes = document.createElement('div');
  rankingModes.className = 'ranking-mode-tabs';
  rankingModes.setAttribute('role', 'group');
  rankingModes.innerHTML = '<button type="button" data-ranking-mode="Arena" data-online="arena" aria-pressed="true">Arène 1v1</button><button type="button" data-ranking-mode="Invasion" data-online="invasion" aria-pressed="false">Invasion</button><button type="button" data-ranking-mode="Defense" data-online="defense" aria-pressed="false">Monde envahi</button>';
  if (rankingHeader && rankingTable) rankingHeader.append(rankingModes);
  function updateRankingModeLabels() {
    if (rankingHeader) rankingHeader.dataset.mode = rankingMode;
    rankingModes.setAttribute('aria-label', t('online_mode', 'Mode'));
    const active = rankingModes.querySelector('[data-ranking-mode="' + rankingMode + '"]');
    if (rankingHeading && active) rankingHeading.textContent = active.textContent;
    if (rankingIntro) rankingIntro.hidden = rankingMode !== 'Arena';
    if (playerDialog && active) playerDialog.querySelector('.leaderboard-player-eyebrow').textContent = active.textContent;
  }
  translate(); updateRankingModeLabels();
  function rankingMessage(key, fallback, announceLoading = true) {
    if (migrationPending && key !== 'legacy_local_migration_pending') {
      key = ''; fallback = ''; announceLoading = false;
    }
    rankingStatusKey = key;
    rankingLoading = key === 'leaderboard_loading' && announceLoading;
    renderNotice();
    if (!rankingStatus) return;
    rankingStatus.hidden = !key || key === 'leaderboard_loading';
    rankingStatus.textContent = key && key !== 'leaderboard_loading' ? t(key, fallback) : '';
  }
  const escapeCell = value => $('<span>').text(value == null ? '—' : String(value)).html();
  const languageFlags = {fra:['fr','Français'],eng:['us','English'],deu:['de','Deutsch'],ita:['it','Italiano'],spaes:['es','Español (España)'],spaar:['mx','Español (Latinoamérica)'],por:['br','Português'],pol:['pl','Polski'],rus:['ru','Русский'],jap:['jp','日本語'],kor:['kr','한국어'],chi:['cn','简体中文'],zht:['tw','繁體中文'],tha:['th','ไทย'],ara:['ae','العربية']};
  function languageFlag(language) {
    const flag = typeof language === 'string' && Object.prototype.hasOwnProperty.call(languageFlags, language) ? languageFlags[language] : null;
    return flag ? $('<img>').attr({src:'/static/flags/' + flag[0] + '.svg', alt:flag[1], title:flag[1]}).prop('outerHTML') : '—';
  }
  function currentTable() {
    return window.jQuery && $.fn.DataTable && rankingTable ? $(rankingTable).DataTable() : null;
  }
  function clearRankingSummary() {
    summaryRequest?.controller.abort();
    summaryRequest = null;
    rankingSummary.hidden = true;
    rankingSummary.replaceChildren();
  }
  function renderRankingSummary() {
    if (!summaryRequest) return;
    const {counts, total, filtered, failed} = summaryRequest;
    const format = new Intl.NumberFormat(document.documentElement.lang || 'fr', {maximumFractionDigits:2});
    rankingSummary.setAttribute('aria-label', t('stats_title', 'Statistiques'));
    rankingSummary.setAttribute('aria-busy', String(!counts && !failed));
    rankingSummary.hidden = false;
    if (!counts) {
      rankingSummary.textContent = failed ? t('stats_unavailable', 'Statistiques indisponibles.') : t('leaderboard_loading', 'Chargement du classement…');
      return;
    }
    const results = outcomeTotal(counts);
    rankingSummary.innerHTML = `
      <div class="players-balance"><strong class="players-rate"></strong><div><span></span><span></span></div></div>
      <div class="ranking-figures"><div class="player-distribution" aria-hidden="true"><i></i><i></i><i></i></div></div>`;
    const ring = rankingSummary.querySelector('.players-rate');
    ring.textContent = formatWinRate(results ? 100 * counts[0] / results : null);
    ring.style.setProperty('--won', results ? 100 * counts[0] / results + '%' : '0%');
    ring.style.setProperty('--decided', results ? 100 * (counts[0] + counts[1]) / results + '%' : '0%');
    const labels = rankingSummary.querySelectorAll('.players-balance span');
    labels[0].textContent = t('stats_win_rate', 'Taux de victoire');
    labels[1].textContent = t('player_result_total', 'Résultats cumulés') + ' · ' + format.format(results);
    const stripe = rankingSummary.querySelector('.player-distribution');
    const figures = [
      ['players', t('menu_players', 'Joueurs'), filtered],
      ['victories', t('victories', 'Victoires'), counts[0]],
      ['defeats', t('defeats', 'Défaites'), counts[1]]
    ];
    if (rankingMode === 'Arena') figures.push(['draws', t('draw', 'Égalité'), counts[2]]);
    for (const [key, label, value] of figures) {
      const metric = document.createElement('div'), number = document.createElement('strong');
      number.dataset.rankingStat = key;
      number.textContent = format.format(value);
      if (key === 'players' && filtered !== total) number.dataset.of = ' / ' + format.format(total);
      metric.append(number, label);
      stripe.before(metric);
    }
    paintDistribution(stripe, counts);
  }
  async function fetchRankingPage(params, signal) {
    const foreground = rankingActive() && rankingMode === params.get('mode');
    const result = await call('entries?' + params.toString(), {signal, priority:foreground ? 'auto' : 'low'});
    const page = Number(params.get('page')), size = Number(params.get('per_page'));
    if (!result || result.mode !== params.get('mode') || result.page !== page || result.per_page !== size ||
        !Array.isArray(result.entries) || result.entries.length > size || !Number.isSafeInteger(result.total) ||
        !Number.isSafeInteger(result.filtered_total) || result.filtered_total < result.entries.length || result.filtered_total > result.total) {
      throw Error('invalid response');
    }
    return result;
  }
  // The totals and the paginated rows come from the same pass over the API.
  async function collectRankingCounts(first, params, ranking) {
    const counts = [0, 0, 0], ranks = new Set();
    const start = (first.page - 1) * first.per_page;
    const query = new URLSearchParams(params);
    for (let offset = 0; offset < first.filtered_total;) {
      let page = first;
      if (offset !== start) {
        // Use the largest aligned range that does not overlap the visible page.
        const size = [20, 10, 5].find(n => offset % n === 0 && (offset > start || offset + n <= start));
        query.set('per_page', size);
        query.set('page', offset / size + 1);
        ranking.pending = fetchRankingPage(query, ranking.controller.signal);
        page = await ranking.pending;
        ranking.pending = null;
      }
      if (page.total !== first.total || page.filtered_total !== first.filtered_total ||
          page.entries.length !== Math.min(page.per_page, first.filtered_total - offset)) throw Error('incomplete ranking');
      for (const entry of page.entries) {
        if (!Number.isSafeInteger(entry.rank) || entry.rank < 1 || ranks.has(entry.rank) || typeof entry.name !== 'string') throw Error('invalid player');
        ranks.add(entry.rank);
        const values = outcomeCounts(entry.stats || {}, first.mode);
        if (outcomeTotal(values) == null) throw Error('missing outcomes');
        values.forEach((value,i) => { counts[i] += value; });
      }
      ranking.rows.push(...page.entries);
      offset += page.per_page;
    }
    if (outcomeTotal(counts) == null) throw Error('invalid totals');
    return counts;
  }
  function defaultRanking(params) {
    return !params.get('search') &&
      params.get('sort') === 'rank' && params.get('direction') === 'asc';
  }
  function rankingKey(params) {
    return JSON.stringify(['mode','search','sort','direction'].map(key => params.get(key)));
  }
  function readRanking(params, freshPage, controller = new AbortController()) {
    const entry = {controller, rows:[], key:rankingKey(params)};
    const firstPage = freshPage ? Promise.resolve(freshPage) : fetchRankingPage(params, controller.signal);
    entry.page = firstPage.then(result => {
      entry.loadedAt = Date.now();
      entry.total = result.total;
      entry.filtered = result.filtered_total;
      return result;
    });
    entry.counts = entry.page.then(first => collectRankingCounts(first, params, entry))
      .then(counts => { entry.results = counts; return counts; })
      .catch(() => { entry.failed = true; entry.rows = []; return null; });
    return entry;
  }
  function prepareRanking(mode, freshPage = null) {
    const existing = preparedRankings.get(mode);
    if (!freshPage && existing && !existing.failed) return existing;
    existing?.controller.abort();
    const params = new URLSearchParams({mode, per_page:String(freshPage?.per_page ?? 10), page:String(freshPage?.page ?? 1), search:'', sort:'rank', direction:'asc'});
    const entry = readRanking(params, freshPage);
    preparedRankings.set(mode, entry);
    return entry;
  }
  async function preparedPage(entry, start, size) {
    const first = await entry.page;
    const end = Math.min(start + size, first.filtered_total);
    // A click during the scan can use each range as soon as it arrives.
    // Never start a second request or wait for pages beyond the requested one.
    if (entry.rows.length < end && size === first.per_page && start === (first.page - 1) * size) return first;
    while (entry.rows.length < end && entry.pending) await entry.pending;
    if (entry.failed || entry.rows.length < end) throw Error('incomplete page');
    return {...first, page:start / size + 1, per_page:size, entries:entry.rows.slice(start, end)};
  }
  function canPreloadRankings() {
    return rankingContentVisible && !participationBlocked(lastParticipationSettings) && !needsTermsReview(lastParticipationSettings);
  }
  function isRankingFresh(loadedAt) {
    const age = Date.now() - loadedAt;
    return age >= 0 && age < rankingFreshness;
  }
  async function prepareOtherRankings() {
    if (!(await migrationCheck) || preloadQueue || !canPreloadRankings()) return;
    const queue = ['Invasion', 'Defense'];
    preloadQueue = queue;
    for (const mode of queue) {
      if (preloadQueue !== queue || !canPreloadRankings()) return;
      const entry = preparedRankings.get(mode) || prepareRanking(mode);
      await entry.counts;
    }
  }
  function updateCachedPage(ranking, page) {
    // A presence refresh may change names, avatars or activity. If ranks or
    // results have changed, rebuild the list and totals together instead.
    const start = (page.page - 1) * page.per_page;
    if (page.entries.length !== Math.min(page.per_page, page.filtered_total - start)) return false;
    const unchanged = page.entries.every((player, index) => {
      const old = ranking.rows[start + index];
      if (old?.rank !== player.rank) return false;
      const counts = outcomeCounts(old.stats, page.mode);
      return outcomeCounts(player.stats || {}, page.mode).every((n, i) => n === counts[i]);
    });
    if (unchanged) ranking.rows.splice(start, page.entries.length, ...page.entries);
    return unchanged;
  }
  async function updateRankingSummary(result, params, preload) {
    if (!rankingActive() && !startupRanking) return;
    const search = params.get('search'), {total, filtered_total:filtered} = result;
    const previous = summaryRequest;
    if (preload && previous?.ranking === preload) return;
    if (!preload && previous?.ranking?.results && !previous.stale && previous.ranking.key === rankingKey(params) &&
        previous.total === total && previous.filtered === filtered && updateCachedPage(previous.ranking, result)) return;
    const keepVisible = previous?.stale && previous.counts && previous.search === search;
    if (keepVisible) previous.controller.abort();
    else clearRankingSummary();
    const controller = new AbortController();
    const snapshot = {controller, search, total, filtered, ranking:preload, counts:preload?.results};
    summaryRequest = snapshot;
    if (snapshot.counts) { renderRankingSummary(); return; }
    // Keep the figures visible while fetching the server's new sort order.
    const cached = !search && !defaultRanking(params) && preparedRankings.get(result.mode);
    if (cached?.results && cached.total === total && cached.filtered === filtered && isRankingFresh(cached.loadedAt)) {
      snapshot.counts = cached.results;
      renderRankingSummary();
    } else if (keepVisible) rankingSummary.setAttribute('aria-busy', 'true');
    else renderRankingSummary();
    try {
      // The opening sync can replace the initial page. Avoid fetching the rest twice.
      if (!preload && openingSync && filtered > result.entries.length) await openingSync;
      if (controller.signal.aborted) return;
      snapshot.ranking = preload || (defaultRanking(params) ? prepareRanking(result.mode, result) : readRanking(params, result, controller));
      snapshot.counts = await snapshot.ranking.counts;
      snapshot.failed = !snapshot.counts;
    } catch (_) {
      snapshot.failed = true;
    }
    if (summaryRequest === snapshot) {
      renderRankingSummary();
      // The user may have visited the page before the startup checks completed.
      if (!preload && result.mode === 'Arena' && snapshot.counts) prepareOtherRankings();
    }
  }
  window.createLeaderboardTableOptions = function (language) {
    const searchLabel = $('<span>').html(language?.search || 'Search').text().replace(/\s*[:：]\s*$/, '').trim();
    return {language: {...language, search:'', searchPlaceholder:searchLabel + '…'}, serverSide:true, processing:true, pageLength:10, lengthChange:true, lengthMenu:[5,10,20],
      initComplete:function () {
        document.querySelector('#table_multi_filter input')?.setAttribute('aria-label', searchLabel);
      },
      columnDefs:[{targets:3, orderable:false, searchable:false}], order:[[0,'asc']],
      ajax:async function (query, done) {
        const draw = nextRankingDraw;
        nextRankingDraw = '';
        if (!rankingContentVisible || (!rankingActive() && !startupRanking)) {
          done({draw:query.draw, recordsTotal:0, recordsFiltered:0, data:[]});
          return;
        }
        const request = ++rankingRequest, mode = rankingMode;
        const fields = ['rank','language','name',null,'level','score','victory','defeat','egality','ratio','combats'];
        const order = query.order && query.order[0] || {column:0, dir:'asc'};
        const pageSize = [5, 10, 20].includes(query.length) ? query.length : 10;
        const params = new URLSearchParams({mode, per_page:String(pageSize), page:String(Math.floor(query.start / pageSize) + 1), search:String(query.search.value || '').slice(0,80), sort:fields[order.column] || 'rank', direction:order.dir === 'desc' ? 'desc' : 'asc'});
        const current = summaryRequest?.ranking;
        const sameOrder = current?.key === rankingKey(params);
        if (summaryRequest && summaryRequest.search !== params.get('search')) clearRankingSummary();
        rankingFetchPending = true; updateRefreshButton();
        try {
          // Only navigation reuses a list. A reload (including the presence
          // timer or the refresh button) must still reach the service.
          let preload = null;
          if (draw === 'page' && sameOrder && !current.failed) preload = current;
          else if (defaultRanking(params) && (startupRanking || draw === 'switch' || (current && !sameOrder))) {
            preload = startupRanking || prepareRanking(mode);
          }
          rankingMessage('leaderboard_loading', 'Chargement du classement…', rankingActive() && !preload?.loadedAt);
          const result = await (preload ? preparedPage(preload, query.start, pageSize) : fetchRankingPage(params));
          if (!rankingContentVisible || request !== rankingRequest) { done({draw:query.draw, recordsTotal:0, recordsFiltered:0, data:[]}); return; }
          const players = new Map();
          const rows = result.entries.map(entry => {
            if (!Number.isSafeInteger(entry.rank) || entry.rank < 1 || players.has(entry.rank) || typeof entry.name !== 'string') throw Error('invalid player');
            players.set(entry.rank, entry);
            const stats = entry.stats || {};
            const validAvatar = typeof entry.avatar === 'string' && entry.avatar.length <= 280000 && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(entry.avatar);
            const avatar = validAvatar ? $('<img alt="">').attr('src', entry.avatar).prop('outerHTML') : '<div class="fakeImageuser" aria-hidden="true"></div>';
            const name = $('<span class="leaderboard-player-name">').text(entry.name).attr('title', entry.name).prop('outerHTML');
            const active = entry.tracker_active === true
              ? $('<span class="leaderboard-active-indicator" role="img">').attr({title:t('leaderboard_tracker_active', 'Tracker actif récemment'), 'aria-label':t('leaderboard_tracker_active', 'Tracker actif récemment')}).prop('outerHTML')
              : '';
            const rate = playerWinRate(stats, outcomeCounts(stats, mode));
            return [entry.rank, languageFlag(entry.language), name, '<span class="leaderboard-avatar-frame">' + avatar + active + '</span>', escapeCell(entry.level), escapeCell(entry.score), escapeCell(stats.victory), escapeCell(stats.defeat), escapeCell(mode === 'Arena' ? stats.egality : null), formatWinRate(rate), escapeCell(stats.combats)];
          });
          rankingPlayers = players;
          if (!preload || draw !== 'page') {
            rankingLastResponseAt = preload ? preload.loadedAt : Date.now();
            schedulePresenceRefresh(rankingFreshness);
          }
          rankingMessage('', '');
          updateRankingSummary(result, params, preload);
          done({draw:query.draw, recordsTotal:result.total, recordsFiltered:result.filtered_total, data:rows});
          if (preload && draw !== 'page' && !startupRanking) refreshPreparedRankingIfStale(request);
        } catch (_) {
          if (request === rankingRequest) {
            startupRanking = null;
            clearRankingSummary();
            rankingPlayers.clear();
            if (rankingActive()) {
              schedulePresenceRefresh(60000);
              rankingMessage('leaderboard_error', 'Impossible de charger le classement.');
            } else rankingMessage('', '');
          }
          done({draw:query.draw, recordsTotal:0, recordsFiltered:0, data:[]});
        } finally { if (request === rankingRequest) { rankingFetchPending = false; updateRefreshButton(); } }
      }};
  };
  if (rankingTable) { const table = currentTable(); if (table) table.destroy(); $(rankingTable).DataTable(window.createLeaderboardTableOptions(window.currentLeaderboardLanguage)); }
  setRankingParticipation(false);
  async function loadRanking(usePreparedMode = false) {
    clearRankingSummary();
    nextRankingDraw = usePreparedMode ? 'switch' : '';
    const table = currentTable();
    if (table && table.ajax) table.ajax.reload(null, true);
  }
  function refreshPreparedRankingIfStale(request) {
    if (request !== rankingRequest || !rankingActive() || !summaryRequest || isRankingFresh(rankingLastResponseAt)) return;
    // Leave the previous complete figures visible while revalidating this mode.
    summaryRequest.stale = true;
    currentTable()?.ajax.reload(null, false);
  }
  // Refresh presence with the existing paginated request, without starting a
  // synchronization or disturbing the manual refresh cooldown.
  function schedulePresenceRefresh(delay) {
    clearTimeout(rankingPresenceTimer);
    rankingPresenceTimer = setTimeout(refreshPresenceIfStale, delay);
  }
  function refreshPresenceIfStale() {
    if (!rankingContentVisible || document.hidden || !rankingActive()) return;
    if (rankingFetchPending || openingSync || refreshPending) { schedulePresenceRefresh(10000); return; }
    const age = Date.now() - rankingLastResponseAt;
    if (rankingLastResponseAt && age >= 0 && age < rankingFreshness) { schedulePresenceRefresh(rankingFreshness - age); return; }
    const table = currentTable();
    if (table && table.ajax) table.ajax.reload(null, false);
  }
  document.addEventListener('visibilitychange', refreshPresenceIfStale);
  function visibleRanks() {
    const table = currentTable();
    return table ? table.rows({search:'applied', order:'applied'}).data().toArray().map(row => Number(row[0])).filter(rank => rankingPlayers.has(rank)) : [];
  }
  function statHelpText(name) {
    const messages = {
      'win-streak':['stats_streak_help', 'Série actuelle de victoires ou défaites reconnues ; une égalité la remet à zéro.'],
      'loss-streak':['stats_streak_help', 'Série actuelle de victoires ou défaites reconnues ; une égalité la remet à zéro.'],
      'no-result':['stats_noresult_help', 'Combats clôturés par le tracker sans victoire, défaite ou égalité reconnue, y compris certains combats interrompus puis récupérés.'],
      'opponent-left':['stats_left_help', 'Fin de combat signalant le départ de l’adversaire.'],
      abandons:['stats_abandon_help', 'Écart calculé entre les combats comptés et ceux attribués aux autres catégories, dont « Sans résultat ». Il peut refléter des données incomplètes ou incohérentes, et ne prouve pas un abandon.'],
      'connection-errors':['stats_connection_help', 'Combats terminés par une erreur de connexion reconnue.'],
      'game-closed':['stats_closed_help', 'Combats interrompus lorsque la fermeture du jeu a été détectée.']
    };
    if (name === 'rate') return t('stats_rate_explanation', 'Taux de victoire : victoires divisées par les victoires, défaites et égalités enregistrées en arène.');
    if (name === 'score') {
      const label = (key, fallback) => t(key, fallback);
      const half = new Intl.NumberFormat(document.documentElement.lang || 'fr').format(0.5);
      return label('stats_score', 'Score') + ' ≈ (3 × ' + label('victories', 'Victoires') + ' − 2 × ' + label('defeats', 'Défaites') + ' + ' + label('draw', 'Égalité') + ' + ' + half + ' × ' + label('stats_opponent_left', 'Adversaires partis') + ' − ' + label('stats_game_closed', 'Jeu fermé en combat') + ') ÷ 30';
    }
    const message = messages[name];
    return message ? t(message[0], message[1]) : t('leaderboard_stat_info', 'Valeur enregistrée pour ce personnage dans le mode affiché.');
  }
  function ensureStatHelp() {
    if (!playerDialog || !window.createTrackerInfoButton) return;
    playerDialog.querySelectorAll('[data-player-stat]').forEach(value => {
      const cell = value.parentElement;
      if (!cell || cell.querySelector('.tracker-info-button')) return;
      const name = value.dataset.playerStat;
      const heading = document.createElement('div');
      heading.className = 'leaderboard-stat-label';
      const label = cell.querySelector('[data-i18n]');
      cell.insertBefore(heading, value);
      if (label) heading.appendChild(label);
      heading.appendChild(window.createTrackerInfoButton(() => statHelpText(name), () => label?.textContent || ''));
    });
  }
  function showPlayer(rank) {
    const entry = rankingPlayers.get(rank);
    if (!entry || !playerDialog) return;
    ensureStatHelp();
    selectedRank = rank;
    const stats = entry.stats || {};
    document.getElementById('leaderboard_player_name').textContent = entry.name;
    translateProfileLinks();
    updateProfileLinks(entry.steam_id);
    document.getElementById('leaderboard_player_rank').textContent = entry.rank;
    document.getElementById('leaderboard_player_level').textContent = entry.level ?? '—';
    const avatar = document.getElementById('leaderboard_player_avatar');
    const validAvatar = typeof entry.avatar === 'string' && entry.avatar.length <= 280000 && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(entry.avatar);
    avatar.hidden = !validAvatar; document.getElementById('leaderboard_player_no_avatar').hidden = validAvatar;
    if (validAvatar) avatar.src = entry.avatar; else avatar.removeAttribute('src');
    const counts = outcomeCounts(stats, rankingMode);
    const rate = playerWinRate(stats, counts);
    const values = {victories:stats.victory, defeats:stats.defeat, draws:rankingMode === 'Arena' ? stats.egality : null, fights:stats.combats, rate:formatWinRate(rate), score:entry.score, 'win-streak':stats.maxVictory, 'loss-streak':stats.maxDefeat, 'no-result':stats.noResult, 'opponent-left':stats.fight_exit, abandons:stats.abandon, 'connection-errors':stats.connexionError, 'game-closed':stats.gameExit};
    playerDialog.querySelectorAll('[data-player-stat]').forEach(node => { node.textContent = values[node.dataset.playerStat] ?? '—'; });
    renderPlayerResults(counts, rate);
    playerDialog.querySelector('.leaderboard-player-card').scrollTop = 0;
    const ranks = visibleRanks(), index = ranks.indexOf(rank);
    playerDialog.querySelector('.leaderboard-player-prev').disabled = index <= 0;
    playerDialog.querySelector('.leaderboard-player-next').disabled = index < 0 || index >= ranks.length - 1;
    if (!playerDialog.open) {
      playerDialog.showModal();
    } else if (!playerDialog.contains(document.activeElement) || document.activeElement.closest('[hidden], :disabled')) {
      // Changing player can hide the focused profile link or disable the last arrow.
      playerDialog.focus({preventScroll:true});
    }
  }
  function navigatePlayer(offset) {
    const ranks = visibleRanks(), index = ranks.indexOf(selectedRank);
    if (index >= 0 && ranks[index + offset] != null) showPlayer(ranks[index + offset]);
  }
  if (rankingTable) {
    $(rankingTable).on('page.dt length.dt', () => { nextRankingDraw = 'page'; }).on('draw.dt', function () {
      const table = currentTable();
      $(rankingTable).find('tbody tr').each(function () { const row = table.row(this).data(); if (row && rankingPlayers.has(Number(row[0]))) $(this).attr('tabindex', '0'); });
    }).on('click keydown', 'tbody tr', function (event) {
      if (event.type === 'keydown' && event.key !== 'Enter' && event.key !== ' ') return;
      const row = currentTable().row(this).data();
      if (row && rankingPlayers.has(Number(row[0]))) { event.preventDefault(); showPlayer(Number(row[0])); }
    });
  }
  if (playerDialog) {
    playerDialog.querySelector('.leaderboard-player-close').addEventListener('click', () => playerDialog.close());
    playerDialog.querySelector('.leaderboard-player-prev').addEventListener('click', () => navigatePlayer(-1));
    playerDialog.querySelector('.leaderboard-player-next').addEventListener('click', () => navigatePlayer(1));
    playerDialog.addEventListener('keydown', event => { if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') { event.preventDefault(); navigatePlayer(event.key === 'ArrowLeft' ? -1 : 1); } });
  }
  const refreshCooldownKey = 'tracker.leaderboard.last-refresh-at';
  let lastRefreshAt = 0;
  async function refreshRanking() {
    const epoch = noticeEpoch;
    let waiting = false;
    try {
    await initialSettings;
    if (epoch !== noticeEpoch || !document.getElementById('menu_button_multi').classList.contains('active')) return;
    const attempt = () => {
      if (epoch !== noticeEpoch || !document.getElementById('menu_button_multi').classList.contains('active')) return 0;
      const now = Date.now();
      let previous = lastRefreshAt <= now ? lastRefreshAt : 0;
      try {
        for (const key of [refreshCooldownKey, syncCooldownKey]) {
          const stored = Number(localStorage.getItem(key));
          if (Number.isFinite(stored) && stored <= now) previous = Math.max(previous, stored);
        }
      } catch (_) { /* Per-tab cooldown remains available. */ }
      const deadline = Math.max(previous ? previous + 10000 : 0, serverCooldownUntil);
      noticeAllowed = true;
      if (deadline > now) return deadline;
      if (!enabled) {
        lastRefreshAt = now;
        try { localStorage.setItem(refreshCooldownKey, String(now)); } catch (_) { /* Per-tab fallback. */ }
      }
      return 0;
    };
    const deadline = navigator.locks && navigator.locks.request ? await navigator.locks.request('tracker-leaderboard-sync', attempt) : attempt();
    if (epoch !== noticeEpoch || !document.getElementById('menu_button_multi').classList.contains('active')) return;
    if (deadline) {
      waiting = true;
      showRefreshCountdown(deadline, refreshRanking);
      return;
    }
    if (enabled) {
      show('syncing');
      const result = await sync(true, true);
      if (epoch !== noticeEpoch || !document.getElementById('menu_button_multi').classList.contains('active')) return;
      if (result && result.state === 'rate_limited') {
        syncNotice = '';
        const wait = Math.max(250, Number(result.retry_after_ms) || Math.max(0, serverCooldownUntil - Date.now()) || 10000);
        waiting = true;
        showRefreshCountdown(Date.now() + wait, refreshRanking);
        return;
      }
    }
    preparedRankings.get(rankingMode)?.controller.abort();
    preparedRankings.delete(rankingMode);
    await loadRanking();
    } finally {
      if (!waiting) { refreshPending = false; updateRefreshButton(); }
    }
  }
  if (rankingRefresh) rankingRefresh.addEventListener('click', () => {
    if (refreshPending) return;
    clearTimeout(openingRetryTimer);
    refreshPending = true;
    updateRefreshButton();
    refreshRanking();
  });
  rankingModes.addEventListener('click', event => {
    const button = event.target.closest('[data-ranking-mode]');
    if (!button || !rankingModes.contains(button) || rankingMode === button.dataset.rankingMode) return;
    rankingMode = button.dataset.rankingMode; selectedRank = null;
    rankingModes.querySelectorAll('[data-ranking-mode]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    if (playerDialog && playerDialog.open) playerDialog.close();
    rankingPlayers.clear();
    noticeAllowed = true; updateRankingModeLabels(); loadRanking(true);
  });
  const mainMenu = document.querySelector('.main-menu');
  if (mainMenu) mainMenu.addEventListener('click', event => {
    const item = event.target.closest('li');
    if (!item || item.classList.contains('character-menu')) return;
    if (!startupRanking) clearRankingSummary();
    noticeEpoch++;
    clearTimeout(openingRetryTimer);
    noticeAllowed = false;
    syncNotice = '';
    rankingLoading = false;
    if (refreshNoticeUntil) { refreshPending = false; updateRefreshButton(); }
    clearInterval(refreshCountdownTimer);
    refreshNoticeUntil = 0;
    renderNotice();
  }, true);
  rankingTab.addEventListener('click', () => {
    if (rankingActive()) {
      rankingVisited = true;
      const openingEpoch = noticeEpoch;
      const reuse = !!startupRanking && !summaryRequest?.failed;
      const openingRequest = rankingRequest;
      startupRanking = null;
      const synchronizeOpening = async () => {
        if (enabled && openingEpoch === noticeEpoch && rankingActive()) {
          const result = await sync(true, true);
          if (!reuse && result && result.state === 'success' && openingEpoch === noticeEpoch && rankingActive()) await loadRanking();
          else if (result && result.state === 'rate_limited' && openingEpoch === noticeEpoch) {
            openingRetryTimer = setTimeout(synchronizeOpening, Math.max(250, Number(result.retry_after_ms) || 10000));
          }
        }
      };
      const task = initialSettings.then(synchronizeOpening);
      openingSync = task;
      updateRefreshButton();
      if (reuse) currentTable()?.columns.adjust();
      else loadRanking();
      task.finally(() => {
        if (openingSync === task) openingSync = null;
        updateRefreshButton();
        if (reuse && openingEpoch === noticeEpoch) refreshPreparedRankingIfStale(openingRequest);
      });
    }
  });
  document.addEventListener('ui-language-change', () => {
    if (activeState) show(activeState);
    if (dialog.open) {
      if (dialog.dataset.action === 'steam') renderSteamStepText(dialog.dataset.step);
      else renderConsentText(dialog.dataset.disabling === '1');
    }
    updateRankingModeLabels();
    renderRankingSummary();
    if (rankingStatusKey) rankingMessage(rankingStatusKey, rankingStatusKey === 'leaderboard_loading' ? 'Chargement du classement…' : rankingStatusKey === 'leaderboard_participation_required' ? 'Pour voir les joueurs, activez la participation dans Configuration → Classement en ligne et acceptez les conditions.' : 'Impossible de charger le classement.', rankingLoading);
    else renderNotice();
  });
  window.addEventListener('focus', () => { if (supportsObservation && enabled && !(dialog.open && dialog.dataset.action === 'steam')) refreshSteamConnection(); });
  // This separate, read-only endpoint remains available when ranking routes
  // are suspended. It never changes local scores or the saved identities.
  const migrationCheck = fetch('/local-migration-status', {cache:'no-store'}).then(response => response.ok ? response.json() : null).then(result => {
    if (!result) return false;
    if (!['legacy_local_migration_pending', 'legacy_local_migration_unverifiable'].includes(result.state)) return true;
    migrationPending = true;
    localMigrationNotice.dataset.online = result.state;
    rankingMigrationNotice.dataset.online = result.state;
    localMigrationNotice.hidden = false;
    rankingMigrationNotice.hidden = false;
    section.querySelectorAll(':scope > *').forEach(node => {
      if (node !== localMigrationNotice && node !== participationReport) node.inert = true;
    });
    [dialog, characterDialog].forEach(node => { if (node.open) node.close(); });
    participationNotice.hidden = true;
    rankingModes.inert = true;
    setRankingParticipation(false);
    rankingMessage('', '');
    translate();
    return false;
  }).catch(() => false);
  const initialSettings = settings(false);
  initialSettings.then(async s => {
    if (needsTermsReview(s)) setTimeout(() => {
      if (enabled && needsTermsReview(lastParticipationSettings) && !document.querySelector('dialog[open]')) showDialog(false, true);
    }, 1000);
    if (s && s.state === 'syncing' && !busy) {
      busy = true;
      await watchSync(s).catch(() => show('offline')).finally(() => { busy = false; });
    }
    // Read only after startup checks. Opening the tab still owns the usual sync.
    if (!s || !(await migrationCheck) || rankingVisited || !rankingTable || !canPreloadRankings()) return;
    const arena = prepareRanking('Arena');
    startupRanking = arena;
    loadRanking();
    await arena.counts;
    if (arena.loadedAt && !arena.controller.signal.aborted) prepareOtherRankings();
  });
})();

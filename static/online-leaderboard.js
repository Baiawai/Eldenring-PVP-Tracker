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
  const characterRow = document.createElement('div'); characterRow.className = 'form_single online-character-row';
  characterRow.innerHTML = '<span class="form_single_left" data-online="character_select_ranking_question"></span><div class="form_single_right"><span class="online-character-state" role="status" aria-live="polite"></span><button type="button" class="online-character-change" data-online="online_character_configure"></button></div>';
  const characterState = characterRow.querySelector('.online-character-state');
  const characterChange = characterRow.querySelector('.online-character-change');
  const characterDialog = document.createElement('dialog'); characterDialog.className = 'online-character-dialog';
  characterDialog.setAttribute('aria-labelledby', 'online_character_dialog_title');
  characterDialog.innerHTML = '<h2 id="online_character_dialog_title"></h2><p class="online-character-name"></p><p data-character-help></p><p data-character-stop></p><p class="online-character-error" role="status" aria-live="polite"></p><div class="online-dialog-actions"><button type="button" data-character-close></button><button type="button" data-character-no></button><button type="button" data-character-yes></button></div>';
  document.body.appendChild(characterDialog);
  const characterName = characterDialog.querySelector('.online-character-name');
  const characterError = characterDialog.querySelector('.online-character-error');
  const characterClose = characterDialog.querySelector('[data-character-close]');
  const characterNo = characterDialog.querySelector('[data-character-no]');
  const characterYes = characterDialog.querySelector('[data-character-yes]');
  const richRow = document.createElement('div'); richRow.className = 'form_single online-character-row';
  richRow.innerHTML = '<span class="form_single_left" data-online="rich_data_label"></span><div class="form_single_right"><span class="online-character-state" role="status" aria-live="polite"></span><button type="button" class="online-character-change" data-online="online_character_configure"></button></div>';
  const richState = richRow.querySelector('.online-character-state');
  const richChange = richRow.querySelector('button');
  const richDialog = document.createElement('dialog'); richDialog.className = 'online-character-dialog';
  richDialog.setAttribute('aria-labelledby', 'rich_character_dialog_title');
  richDialog.innerHTML = '<h2 id="rich_character_dialog_title"></h2><p class="online-character-name"></p><p data-rich-help></p><p data-rich-stop></p><p class="online-character-error" role="status" aria-live="polite"></p><div class="online-dialog-actions"><button type="button" data-rich-close></button><button type="button" data-rich-no></button><button type="button" data-rich-yes></button></div>';
  document.body.appendChild(richDialog); section.appendChild(richRow);
  let richBusy = false;
  const observationRow = document.createElement('div'); observationRow.className = 'form_single online-character-row';
  observationRow.innerHTML = '<span class="form_single_left" data-online="observation_data_label"></span><div class="form_single_right"><span class="online-character-state" role="status" aria-live="polite"></span><button type="button" class="online-character-change" data-online="online_character_configure"></button></div>';
  const observationState = observationRow.querySelector('.online-character-state');
  const observationChange = observationRow.querySelector('button');
  const observationDialog = document.createElement('dialog'); observationDialog.className = 'online-character-dialog';
  observationDialog.setAttribute('aria-labelledby', 'observation_dialog_title');
  observationDialog.innerHTML = '<h2 id="observation_dialog_title"></h2><p class="online-character-name"></p><p data-observation-help></p><p data-observation-scope></p><p data-observation-stop></p><p class="online-character-error" role="status" aria-live="polite"></p><div class="online-dialog-actions"><button type="button" data-observation-close></button><button type="button" data-observation-no></button><button type="button" data-observation-yes></button></div>';
  document.body.appendChild(observationDialog); section.appendChild(observationRow);
  let observationBusy = false;
  let migrationPending = false;
  let characterSnapshot = null, characterBusy = false, characterRequest = 0, lastParticipationSettings = null;
  const characterBlocked = () => !!characterSnapshot && (characterSnapshot.tracking_active === true || characterSnapshot.active_combat === true || characterSnapshot.change_blocked === true);
  function renderCharacterControls() {
    const selected = characterSnapshot && characterSnapshot.selected;
    const decision = selected && selected.ranking_consent;
    const decisionText = decision === true ? t('character_tracker_yes', 'Oui') : decision === false ? t('character_tracker_no', 'Non') : t('character_select_ranking_required', 'Choisissez Oui ou Non pour ce personnage.');
    characterState.textContent = selected ? ((selected.name || '') + ' : ' + decisionText) : t('character_selection_required', 'Choisissez un personnage avant de continuer.');
    characterChange.disabled = characterBusy || !selected || !characterSnapshot.snapshot_token || characterSnapshot.state !== 'ready' || characterBlocked();
    characterChange.title = characterBlocked() ? t('online_character_busy', 'Arrêtez le suivi et attendez la fin des opérations avant de modifier ce choix.') : '';
    check.disabled = characterChange.disabled;
    check.checked = decision === true;
    check.title = characterChange.title;
    check.dispatchEvent(new Event('tracker-setting-render'));
    characterDialog.querySelector('h2').textContent = t('character_select_ranking_question', 'Autorisez-vous ce personnage à participer au classement ?');
    characterName.textContent = selected && selected.name || '';
    characterDialog.querySelector('[data-character-help]').textContent = t('character_select_ranking_help', 'Si vous acceptez, son nom, son niveau, son avatar, ses statistiques existantes et ses futurs combats pourront être publiés après activation générale et connexion Steam.');
    characterDialog.querySelector('[data-character-stop]').textContent = t('character_select_ranking_stop', 'Refuser arrête les futurs envois ; une fiche déjà publiée peut rester en ligne.');
    characterClose.textContent = t('character_select_close', 'Fermer');
    characterNo.textContent = t('character_select_ranking_no', 'Non, garder local');
    characterYes.textContent = t('character_select_ranking_yes', 'Oui, autoriser');
    characterClose.disabled = characterBusy;
    characterNo.disabled = characterYes.disabled = characterBusy || !selected || characterBlocked();
    characterNo.setAttribute('aria-pressed', String(decision === false));
    characterYes.setAttribute('aria-pressed', String(decision === true));
    const rich = selected && selected.rich_consent || {};
    const richSync = lastParticipationSettings && lastParticipationSettings.enriched_sync_state;
    let richStatus = t('rich_data_authorized', 'Autorisé — synchronisation selon la disponibilité du serveur');
    if (richSync === 'synced') richStatus = t('rich_data_last_ack', 'Dernier envoi confirmé');
    else if (richSync === 'pending') richStatus = t('rich_data_queued', 'En attente de synchronisation');
    else if (richSync === 'server_update_required') richStatus = t('rich_data_update', 'Le serveur doit être mis à jour pour synchroniser ces données.');
    else if (richSync === 'offline') richStatus = t('online_offline', 'Synchronisation indisponible. Vos statistiques restent enregistrées localement.');
    richState.textContent = !selected ? t('character_selection_required', 'Choisissez un personnage avant de continuer.') :
      rich.delete_pending ? t('rich_data_pending', 'Suppression en attente de confirmation par le serveur.') :
      (rich.allowed ? richStatus : t('character_tracker_no', 'Non'));
    richChange.disabled = richBusy || !selected;
    richDialog.querySelector('h2').textContent = t('rich_data_label', 'Partager les détails du personnage');
    richDialog.querySelector('.online-character-name').textContent = selected && selected.name || '';
    richDialog.querySelector('[data-rich-help]').textContent = t('rich_data_details', 'Avec votre accord, le serveur reçoit pour ce personnage sa classe de départ, son niveau, l’identifiant de son arme et son temps de jeu, ainsi que la version et le type de compilation du tracker. Ces informations pourront servir aux futures fonctionnalités du site.');
    richDialog.querySelector('[data-rich-stop]').textContent = rich.delete_pending ? t('rich_data_pending', 'Suppression en attente de confirmation par le serveur.') : t('rich_data_withdraw', 'Vous pouvez retirer votre accord ; une demande de suppression sera réessayée si le serveur est indisponible.');
    richDialog.querySelector('[data-rich-close]').textContent = t('character_select_close', 'Fermer');
    richDialog.querySelector('[data-rich-no]').textContent = t('character_select_ranking_no', 'Non, garder local');
    richDialog.querySelector('[data-rich-yes]').textContent = t('character_select_ranking_yes', 'Oui, autoriser');
    richDialog.querySelector('[data-rich-close]').disabled = richBusy;
    richDialog.querySelector('[data-rich-no]').disabled = richBusy || !selected || rich.delete_pending === true;
    richDialog.querySelector('[data-rich-yes]').disabled = richBusy || !selected || characterBlocked() || rich.delete_pending === true || selected.ranking_consent !== true || !characterSnapshot.snapshot_token || characterSnapshot.state !== 'ready';
    const observation = selected && selected.observation_consent;
    observationState.textContent = !selected ? t('character_selection_required', 'Choisissez un personnage avant de continuer.') :
      observation && observation.reconnect_required === true ? t('observation_data_reconnect', 'Retrait en attente : reconnectez l’ancienne installation ou l’ancien compte. La suppression ne peut pas être garantie.') :
      !observation || observation.available !== true ? t('observation_data_unavailable', 'Ce réglage est indisponible pour le moment.') :
      observation.delete_pending ? t('observation_data_pending', 'Retrait en attente de confirmation par le serveur.') :
      observation.allowed ? t('observation_data_allowed', 'Autorisé — envoi selon disponibilité du service') : t('character_tracker_no', 'Non');
    observationChange.disabled = observationBusy || !selected || !observation || observation.available !== true;
    observationDialog.querySelector('h2').textContent = t('observation_data_label', 'Partager les rencontres Steam');
    observationDialog.querySelector('.online-character-name').textContent = selected && selected.name || '';
    observationDialog.querySelector('[data-observation-help]').textContent = t('observation_data_details', 'Avec votre accord pour ce personnage, le site pourra publier les SteamID et pseudos des joueurs rencontrés, leurs rôles, événements et résultats, l’hôte, la date, la durée et le ping moyen disponibles. Leurs noms en jeu et pays estimés disponibles peuvent aussi être publiés.');
    observationDialog.querySelector('[data-observation-scope]').textContent = t('observation_data_future_only', 'Seules les nouvelles rencontres observées après votre accord pourront être envoyées. Les rencontres antérieures ne seront pas envoyées rétroactivement.');
    observationDialog.querySelector('[data-observation-stop]').textContent = observation && observation.reconnect_required === true ? t('observation_data_reconnect', 'Retrait en attente : reconnectez l’ancienne installation ou l’ancien compte. La suppression ne peut pas être garantie.') : observation && observation.delete_pending ? t('observation_data_pending', 'Retrait en attente de confirmation par le serveur.') : t('observation_data_withdraw', 'Vous pouvez retirer votre accord à tout moment. Les nouveaux envois cessent ; le retrait reste en attente jusqu’à confirmation. Les observations liées à cet accord, à ce personnage et à cette installation sont supprimées après confirmation. Les signalements indépendants et les anciennes données non attribuables peuvent rester.');
    observationDialog.querySelector('[data-observation-close]').textContent = t('character_select_close', 'Fermer');
    observationDialog.querySelector('[data-observation-no]').textContent = t('character_select_ranking_no', 'Non, garder local');
    observationDialog.querySelector('[data-observation-yes]').textContent = t('character_select_ranking_yes', 'Oui, autoriser');
    observationDialog.querySelector('[data-observation-close]').disabled = observationBusy;
    observationDialog.querySelector('[data-observation-no]').disabled = observationBusy || !selected || !observation || observation.available !== true || observation.delete_pending === true;
    observationDialog.querySelector('[data-observation-yes]').disabled = observationBusy || !selected || !observation || observation.available !== true || characterBlocked() || observation.delete_pending === true || selected.ranking_consent !== true || !characterSnapshot.snapshot_token || characterSnapshot.state !== 'ready';
    observationDialog.querySelector('[data-observation-no]').setAttribute('aria-pressed', String(!!observation && observation.allowed === false));
    observationDialog.querySelector('[data-observation-yes]').setAttribute('aria-pressed', String(!!observation && observation.allowed === true));
  }
  async function refreshCharacterControls() {
    const request = ++characterRequest;
    try {
      const response = await fetch('/characters/status', {cache:'no-store'});
      const value = await response.json();
      if (!response.ok) throw new Error('request');
      if (request !== characterRequest) return;
      characterSnapshot = value;
    } catch (_) { if (request === characterRequest) characterSnapshot = null; }
    if (request === characterRequest) renderCharacterControls();
  }
  characterChange.addEventListener('click', async () => {
    await refreshCharacterControls();
    if (characterChange.disabled || characterDialog.open) return;
    characterError.textContent = '';
    characterDialog.showModal();
  });
  characterClose.addEventListener('click', () => { if (!characterBusy) characterDialog.close(); });
  characterDialog.addEventListener('cancel', event => { if (characterBusy) event.preventDefault(); });
  async function saveCharacterConsent(consent) {
    const snapshot = characterSnapshot, selected = snapshot && snapshot.selected;
    if (characterBusy || !selected || characterBlocked()) return;
    characterBusy = true; characterError.textContent = ''; renderCharacterControls();
    try {
      const response = await fetch('/characters/consent', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({character_id:selected.id, consent:consent, snapshot_token:snapshot.snapshot_token})});
      const value = await response.json();
      if (!response.ok) { const failure = new Error('request'); failure.code = value.error; throw failure; }
      characterSnapshot = value.status;
      window.trackerSelectedCharacter = value.status && value.status.selected || null;
      window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:window.trackerSelectedCharacter}));
      characterDialog.close();
      if (consent && !enabled) showDialog(false);
      else if (consent && enabled) sync();
    } catch (error) {
      const message = error.code === 'busy' ? ['online_character_busy', 'Arrêtez le suivi et attendez la fin des opérations avant de modifier ce choix.'] :
        ['stale_snapshot', 'character_selection_changed', 'confirmation_required'].includes(error.code) ? ['character_select_stale', 'La sauvegarde a changé. Actualisez les personnages avant de sélectionner.'] :
        ['character_select_select_error', 'Impossible d’enregistrer ce choix. Réessayez.'];
      characterError.textContent = t(message[0], message[1]);
    } finally { characterBusy = false; renderCharacterControls(); }
  }
  characterNo.addEventListener('click', () => saveCharacterConsent(false));
  characterYes.addEventListener('click', () => saveCharacterConsent(true));
  richChange.addEventListener('click', async () => {
    await refreshCharacterControls();
    if (richChange.disabled || richDialog.open) return;
    richDialog.querySelector('.online-character-error').textContent = '';
    richDialog.showModal();
  });
  richDialog.querySelector('[data-rich-close]').addEventListener('click', () => { if (!richBusy) richDialog.close(); });
  richDialog.addEventListener('cancel', event => { if (richBusy) event.preventDefault(); });
  async function saveRichConsent(consent) {
    const snapshot = characterSnapshot, selected = snapshot && snapshot.selected;
    if (richBusy || !selected || (consent && characterBlocked())) return;
    richBusy = true; const errorNode = richDialog.querySelector('.online-character-error'); errorNode.textContent = ''; renderCharacterControls();
    try {
      const response = await fetch('/characters/rich-consent', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({character_id:selected.id, consent, snapshot_token:snapshot.snapshot_token || ''})});
      const value = await response.json();
      if (!response.ok) { const error = Error('request'); error.code = value.error; throw error; }
      characterSnapshot = value.status;
      window.trackerSelectedCharacter = value.status && value.status.selected || null;
      window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:window.trackerSelectedCharacter}));
      richDialog.close(); sync();
    } catch (error) {
      errorNode.textContent = error.code === 'rich_deletion_pending' ? t('rich_data_pending', 'Suppression en attente de confirmation par le serveur.') :
        error.code === 'rich_account_required' || error.code === 'character_consent_required' ? t('rich_data_required', 'Activez le classement pour ce personnage et connectez Steam avant de partager ses détails.') :
        t('character_select_select_error', 'Impossible d’enregistrer ce choix. Réessayez.');
    } finally { richBusy = false; renderCharacterControls(); }
  }
  richDialog.querySelector('[data-rich-no]').addEventListener('click', () => saveRichConsent(false));
  richDialog.querySelector('[data-rich-yes]').addEventListener('click', () => saveRichConsent(true));
  observationChange.addEventListener('click', async () => {
    await refreshCharacterControls();
    if (observationChange.disabled || observationDialog.open) return;
    observationDialog.querySelector('.online-character-error').textContent = '';
    observationDialog.showModal();
  });
  observationDialog.querySelector('[data-observation-close]').addEventListener('click', () => { if (!observationBusy) observationDialog.close(); });
  observationDialog.addEventListener('cancel', event => { if (observationBusy) event.preventDefault(); });
  async function saveObservationConsent(consent) {
    const snapshot = characterSnapshot, selected = snapshot && snapshot.selected;
    if (observationBusy || !selected || !selected.observation_consent || selected.observation_consent.available !== true || (consent && characterBlocked())) return;
    observationBusy = true; const errorNode = observationDialog.querySelector('.online-character-error'); errorNode.textContent = ''; renderCharacterControls();
    try {
      const response = await fetch('/characters/observation-consent', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({character_id:selected.id, consent, snapshot_token:snapshot.snapshot_token || ''})});
      const value = await response.json();
      if (!response.ok) { const error = Error('request'); error.code = value.error; throw error; }
      characterSnapshot = value.status;
      window.trackerSelectedCharacter = value.status && value.status.selected || null;
      window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:window.trackerSelectedCharacter}));
      observationDialog.close(); sync();
    } catch (error) {
      errorNode.textContent = ['observation_deletion_pending', 'observation_withdrawal_pending'].includes(error.code) ? t('observation_data_pending', 'Retrait en attente de confirmation par le serveur.') :
        error.code === 'observation_account_required' || error.code === 'character_consent_required' ? t('observation_data_required', 'Activez le classement pour ce personnage et connectez Steam avant d’autoriser ce partage.') :
        t('character_select_select_error', 'Impossible d’enregistrer ce choix. Réessayez.');
    } finally { observationBusy = false; renderCharacterControls(); }
  }
  observationDialog.querySelector('[data-observation-no]').addEventListener('click', () => saveObservationConsent(false));
  observationDialog.querySelector('[data-observation-yes]').addEventListener('click', () => saveObservationConsent(true));
  const eventReview = document.createElement('div'); eventReview.className = 'form_single online-event-review'; eventReview.hidden = true;
  eventReview.innerHTML = '<span class="form_single_left" data-online="online_conditions_label">Conditions du classement</span><div class="form_single_right"><button type="button" data-online="online_conditions_review">Consulter</button></div>';
  section.appendChild(eventReview);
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
  const localMigrationNotice = document.createElement('p');
  localMigrationNotice.className = 'online-local-migration-notice';
  localMigrationNotice.dataset.online = 'legacy_local_migration_pending';
  localMigrationNotice.setAttribute('role', 'status');
  localMigrationNotice.setAttribute('aria-live', 'polite');
  localMigrationNotice.hidden = true;
  section.prepend(localMigrationNotice);
  parent.appendChild(section);
  tab.addEventListener('click', () => {
    nav.querySelectorAll('.btn_menu_settings').forEach(n => n.classList.remove('active_setting'));
    tab.classList.add('active_setting'); parent.querySelectorAll('.contente_settings').forEach(n => n.classList.add('hide'));
    section.classList.remove('hide');
    refreshCharacterControls();
    const heading = nav.querySelector('.settings-section-title'); if (heading) heading.textContent = t('online_title', 'Classement en ligne');
    if (['not_configured', 'offline', 'restart_required', 'profile_required', 'server_changed', 'server_move_required', 'partial_identity', 'server_transition_blocked', 'fresh_consent_required', 'invalid_statistics', 'event_consent_required', 'event_conflict', 'server_update_required', 'baseline_wait', 'baseline_conflict', 'character_sync_conflict', 'character_account_mismatch', 'character_selection_required', 'character_recovery_error', 'character_consent_required', 'legacy_character_consent_required', 'character_consent_initialization_required', 'legacy_remote_name_mismatch', 'legacy_remote_name_missing', 'delete_pending', 'language_remove_pending', 'steam_cancel_pending', 'steam_remove_pending', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(activeState)) { noticeAllowed = true; show(activeState); }
    if (enabled) refreshSteamConnection();
  });
  const dialog = document.createElement('dialog'); dialog.className = 'online-dialog';
  dialog.innerHTML = '<h2 id="online_dialog_title"></h2><p id="online_dialog_text" role="status" aria-live="polite"></p><pre class="online-diagnostic" id="online_diagnostic" hidden><code></code></pre><input id="online_steam_code" type="text" inputmode="numeric" pattern="[0-9]{8}" maxlength="8" autocomplete="one-time-code" hidden><select id="online_recovery_select" hidden></select><div class="online-dialog-actions"><button type="button" id="online_cancel"></button><button type="button" id="online_keep"></button><button type="button" id="online_accept"></button></div>';
  dialog.setAttribute('aria-labelledby', 'online_dialog_title'); document.body.appendChild(dialog);
  const check = document.getElementById('online_enabled');
  const steamCheck = document.getElementById('online_steam');
  const steamState = document.getElementById('online_steam_state');
  const steamLoginButton = document.getElementById('online_steam_login_button');
  const recoveryButton = document.getElementById('online_recover');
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
  function updateParticipationNotice(s) {
    lastParticipationSettings = s;
    const blocked = migrationPending || !s || s.configured === false || s.migration_available === true || s.partial_identity === true || s.transition_blocked === true || s.server_consent_required === true || ['syncing', 'delete_pending', 'language_remove_pending', 'steam_cancel_pending', 'steam_remove_pending', 'server_changed', 'server_move_required', 'partial_identity', 'server_transition_blocked', 'fresh_consent_required'].includes(s.state);
    const selected = window.trackerSelectedCharacter;
    const individual = !!(s && s.enabled === true && selected && Object.prototype.hasOwnProperty.call(selected, 'ranking_consent') && selected.ranking_consent !== true);
    const message = participationNotice.querySelector('p[data-online]');
    message.dataset.online = individual ? 'character_select_ranking_question' : 'online_invitation_action';
    message.textContent = individual ? t('character_select_ranking_question', 'Autorisez-vous ce personnage à participer au classement ?') : t('online_invitation_action', 'Rejoignez le classement en ligne et comparez vos résultats avec les autres joueurs.');
    participationNotice.hidden = !s || blocked || (s.enabled !== false && !individual);
  }
  async function openParticipationNotice() {
    const menu = document.getElementById('menu_button_settings');
    if (!menu || document.querySelector('dialog[open]')) return;
    if (window.jQuery && window.jQuery('.settings-panel').is(':hidden')) menu.click();
    tab.click();
    const current = await settings();
    if (current && current.enabled === false && !participationNotice.hidden && !document.querySelector('dialog[open]')) showDialog(false);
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
    steamLoginButton.hidden = !enabled || steamConnection === 'connected';
    steamLoginButton.disabled = steamConnection === 'checking';
    steamCheck.disabled = !steamCheck.checked && (!enabled || steamConnection !== 'connected');
    recoveryButton.disabled = !enabled;
    steamCheck.dispatchEvent(new Event('tracker-setting-render'));
  }
  Object.assign(fallbacks, {online_recovery_label:'Récupérer une installation', online_recovery_start:'Récupérer', online_conditions_label:'Conditions du classement', online_conditions_review:'Consulter', online_server_move_button:'Utiliser le serveur public', online_character_configure:'Choisir / modifier', character_select_ranking_question:'Autorisez-vous ce personnage à participer au classement ?', rich_data_label:'Partager les détails du personnage', observation_data_label:'Partager les rencontres Steam'});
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
    event_consent_required:['online_event_consent_required','Acceptez les nouvelles conditions pour reprendre la synchronisation du classement.'],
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
    observation_identity_in_use:['observation_identity_in_use','Pour changer d’installation, retirez d’abord l’accord de partage des rencontres pour les personnages concernés et attendez la confirmation du retrait.'],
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
      const error = Error(['not_configured', 'pending_events', 'active_match', 'pending_operations', 'invalid_data', 'tracking_running', 'fresh_consent_required', 'character_consent_initialization_required', 'steam_account_history_conflict', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(details.error) ? details.error : 'request');
      error.diagnostic = details;
      throw error;
    }
    return r.json();
  }
  let steamDiagnostic = null;
  function renderSteamStepText(step) {
    document.getElementById('online_dialog_title').textContent = step === 'success' ? t('online_steam_connected', 'Connecté') : t('online_steam_waiting', 'Connexion à Steam');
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
      observation_identity_in_use: ['observation_identity_in_use', 'Pour changer d’installation, retirez d’abord l’accord de partage des rencontres pour les personnages concernés et attendez la confirmation du retrait.'],
      recovery_choose: ['online_recovery_choose', 'Choisissez une ancienne installation. Son ancien accès sera désactivé ; son score déjà publié sera conservé.'],
      recovery_empty: ['online_recovery_empty', 'Aucune autre installation publiée n’a été trouvée pour ce compte Steam.'],
      recovery_done: ['online_recovery_done', 'Installation récupérée. Les événements en attente seront envoyés à la prochaine synchronisation.']
    };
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
    dialog.dataset.action = 'steam'; dialog.dataset.step = step;
    const keep = document.getElementById('online_keep');
    keep.hidden = step !== 'ready' || startedParticipation;
    const cancel = document.getElementById('online_cancel'); cancel.hidden = step === 'success';
    const input = document.getElementById('online_steam_code'); input.hidden = !['waiting', 'code', 'invalid_code'].includes(step);
    const recoverySelect = document.getElementById('online_recovery_select'); recoverySelect.hidden = step !== 'recovery_choose';
    const accept = document.getElementById('online_accept'); accept.hidden = false;
    accept.disabled = ['preparing', 'waiting_auto'].includes(step) || (step === 'waiting' && !/^[0-9]{8}$/.test(input.value.trim()));
    renderSteamStepText(step);
  }
  document.getElementById('online_steam_code').addEventListener('input', () => {
    if (dialog.dataset.step === 'waiting') document.getElementById('online_accept').disabled = !/^[0-9]{8}$/.test(document.getElementById('online_steam_code').value.trim());
  });
  async function refreshSteamConnection() {
    if (!enabled) { steamConnection = 'disconnected'; renderSteamConnection(); return; }
    if (steamConnection === 'checking' || (steamConnection !== 'unavailable' && Date.now() - lastSteamCheckAt < 10000)) return;
    const generation = ++steamCheckGeneration;
    lastSteamCheckAt = Date.now();
    if (steamConnection !== 'connected') { steamConnection = 'checking'; renderSteamConnection(); }
    try {
      const result = await call('steam-status?observe=1');
      if (generation !== steamCheckGeneration || !enabled) return;
      steamConnection = result.connected === true ? 'connected' : 'disconnected';
    } catch (_) {
      if (generation !== steamCheckGeneration || !enabled) return;
      steamConnection = 'unavailable';
    }
    renderSteamConnection();
  }
  async function connectSteam(popup) {
    const generation = ++loginGeneration; loginPopup = popup;
    steamDiagnostic = null;
    if (!popup) {
      fetch('/online-leaderboard/steam-browser-diagnostic', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({event:'popup_blocked'})}).catch(() => {});
      steamStep('blocked'); return;
    }
    steamStep('preparing');
    try {
      let existing = null;
      try {
        existing = await call('steam-status?observe=1');
      } catch (error) {
        // A stale or unreadable credential can prevent the observation route
        // from succeeding. The explicit login route can safely recover it.
        if (['restart_required', 'not_configured', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message)) throw error;
      }
      if (existing && typeof existing.confirmation_pending !== 'boolean') throw Error('restart_required');
      if (generation !== loginGeneration) return;
      if (existing && existing.connected && !recoveryMode) {
        try { popup.close(); } catch (_) {}
        ++steamCheckGeneration; lastSteamCheckAt = Date.now(); steamConnection = 'connected'; startedParticipation = false; renderSteamConnection(); steamStep('success');
        if (existing.observation_only === true) await call('steam-status').catch(() => {});
        await sync();
        return;
      }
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
          ++steamCheckGeneration; lastSteamCheckAt = Date.now(); steamConnection = 'connected'; startedParticipation = false; renderSteamConnection();
          steamStep('success');
          if (state.observation_only === true) await call('steam-status').catch(() => {});
          await sync();
          return;
        }
        if (popup.closed) break;
      }
      if (generation === loginGeneration) { steamConnection = 'disconnected'; renderSteamConnection(); steamStep('closed'); }
    } catch (error) {
      if (generation !== loginGeneration) return;
      try { popup.close(); } catch (_) {}
      steamConnection = 'unavailable'; renderSteamConnection();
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
  async function settings(showCompleted = true) {
    const generation = ++settingsGeneration;
    try { const s = await call('settings'); if (generation !== settingsGeneration) return null; observationConflictNotice.hidden = !(Number.isInteger(s.steam_observation_conflicts) && s.steam_observation_conflicts > 0); updateParticipationNotice(s); updateServerCooldown(s); transitionNonce = typeof s.transition_nonce === 'string' ? s.transition_nonce : ''; serverMove.hidden = s.migration_available !== true; serverConsentReview.hidden = s.server_consent_required !== true || s.transition_blocked === true; enabled = s.enabled; setRankingParticipation(enabled === true && s.server_consent_required !== true && s.event_consent_pending !== true); eventReview.hidden = s.server_consent_required === true || !(enabled && s.event_consent_pending); supportsObservation = s.steam_status_observe === true; if (typeof s.language_shared === 'boolean') languageAllowed = s.language_shared; pending = s.state === 'delete_pending'; steamCheck.checked = s.steam_consent === true; renderCharacterControls(); if (enabled && s.configured !== false && supportsObservation && s.server_consent_required !== true) refreshSteamConnection(); else { ++steamCheckGeneration; if (!enabled) steamConnection = 'disconnected'; else if (s.configured === false || s.server_consent_required === true) steamConnection = 'unavailable'; else if (s.state === 'success') steamConnection = 'connected'; else if (steamConnection === 'checking') steamConnection = 'unavailable'; renderSteamConnection(); } show(s.partial_identity === true ? 'partial_identity' : (s.transition_blocked === true ? 'server_transition_blocked' : (s.migration_available === true ? 'server_move_required' : (s.server_consent_required === true ? 'fresh_consent_required' : (enabled && s.configured === false ? 'not_configured' : (s.steam_remove_pending && s.state !== 'syncing' ? 'steam_remove_pending' : (!showCompleted && s.state === 'success' ? '' : s.state))))))); return s; } catch (_) { return null; }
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
    document.getElementById('online_diagnostic').hidden = true;
    document.querySelector('#online_diagnostic code').textContent = '';
    document.getElementById('online_dialog_title').textContent = disabling ? t('online_disable_title','Désactiver la participation') : t('online_consent_title','Participer au classement');
    document.getElementById('online_dialog_text').textContent = disabling ? t('online_disable_text','Souhaitez-vous conserver vos données déjà publiées dans le classement ou demander leur suppression ? La suppression sera réessayée si le serveur est indisponible.') : t('online_consent_text','La participation au classement PvP est facultative. Si vous acceptez, votre pseudo, votre niveau, votre avatar et la langue de jeu sélectionnée sont envoyés au serveur et peuvent être publiés. Un drapeau représente la langue, pas la nationalité. Vous pouvez arrêter de participer à tout moment.');
    if (!disabling) document.getElementById('online_dialog_text').textContent += ' ' + t('online_presence_notice', 'Pour les participants, le classement peut afficher publiquement que leur tracker a été actif récemment.');
    if (!disabling) document.getElementById('online_dialog_text').textContent += ' ' + t('tracker_member_privacy', 'Si vous participez au classement et activez cette option, les SteamID des joueurs connectés sont envoyés au serveur pour être comparés aux comptes Steam vérifiés des participants, même si leur profil n’est pas partagé. Désactiver le partage de profil continue de masquer votre lien Steam public.');
    if (!disabling && document.body.dataset.storeBuild === 'true') document.getElementById('online_dialog_text').textContent += ' ' + t('online_server_consent_domain', 'Le classement public est hébergé sur https://eldenringpvp.com.');
    if (!disabling) document.getElementById('online_dialog_text').textContent += ' ' + t('online_steam_login_required', 'Connectez votre compte Steam pour participer au classement.') + ' ' + t('online_steam_identity_consent', 'Le serveur conserve votre identifiant Steam vérifié. La publication du lien vers votre profil Steam est facultative.');
    if (!disabling) document.getElementById('online_dialog_text').textContent += ' ' + t('online_event_notice', 'Les débuts et résultats des combats, leur mode et leur date sont envoyés au serveur pour calculer le classement. Les anciens scores déjà publiés ne sont pas vérifiés. Les événements sont conservés jusqu’au retrait du profil.');
    if (!disabling) document.getElementById('online_dialog_text').textContent += ' ' + t('online_event_new_only', 'Les statistiques locales existantes seront aussi envoyées au classement. Les nouveaux combats seront ensuite synchronisés.');
    if (!disabling) document.getElementById('online_dialog_text').textContent += ' ' + t('online_player_content_risk', 'Les pseudonymes et avatars sont fournis par les joueurs. Malgré une modération manuelle, des contenus choquants ou inappropriés peuvent apparaître. La nudité et la violence explicite sont interdites ; signale tout contenu sur Discord.');
    document.getElementById('online_cancel').textContent = t('online_cancel','Annuler');
    document.getElementById('online_keep').textContent = t('online_keep','Conserver les données');
    document.getElementById('online_accept').textContent = disabling ? t('online_remove','Retirer les données') : t('online_accept','J’accepte');
  }
  function showDialog(disabling, revalidate = false) {
    if (migrationPending) return;
    startedParticipation = false;
    recoveryMode = false;
    document.getElementById('online_steam_code').hidden = true;
    document.getElementById('online_steam_code').value = '';
    document.getElementById('online_recovery_select').hidden = true;
    const cancel = document.getElementById('online_cancel'); cancel.hidden = false;
    const keep = document.getElementById('online_keep'); keep.hidden = !disabling;
    const accept = document.getElementById('online_accept'); accept.hidden = false; accept.disabled = false;
    renderConsentText(disabling);
    dialog.dataset.action = revalidate ? 'revalidate' : 'participation'; dialog.dataset.disabling = disabling ? '1' : '0'; dialog.dataset.transitionNonce = transitionNonce; dialog.showModal();
  }
  serverMove.querySelector('button').addEventListener('click', async event => {
    if (!window.confirm('https://eldenringpvp.com\n\n' + t('online_server_move_confirm', 'L’ancienne connexion restera sur ce PC. Les statistiques locales restent intactes ; les anciens combats ne seront pas transférés. Vous devrez accepter les conditions et reconnecter Steam. Continuer ?'))) return;
    const button = event.currentTarget; button.disabled = true; serverMoveNotice.hidden = true;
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
    await refreshCharacterControls();
    if (characterChange.disabled || characterDialog.open || dialog.open || characterSnapshot.selected.id !== selectedId) return;
    characterError.textContent = '';
    characterDialog.showModal();
  });
  recoveryButton.addEventListener('click', () => {
    if (!enabled) return;
    startedParticipation = false; recoveryMode = true;
    connectSteam(window.open('', '_blank')); dialog.showModal();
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
    const shouldDisable = dialog.dataset.action === 'steam' && startedParticipation;
    ++loginGeneration;
    if (loginPopup) { try { loginPopup.close(); } catch (_) {} loginPopup = null; }
    dialog.close();
    if (!shouldDisable) { if (dialog.dataset.action === 'steam') await call('steam-cancel', {method:'POST'}).catch(() => {}); return; }
    startedParticipation = false;
    ++settingsGeneration;
    try {
      const s = await call('settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled:false, remove:false})});
      updateParticipationNotice(s);
      enabled = s.enabled; setRankingParticipation(enabled === true && s.server_consent_required !== true && s.event_consent_pending !== true); ++steamCheckGeneration; steamConnection = 'disconnected'; renderSteamConnection();
      renderCharacterControls(); show(s.state);
    } catch (_) { show('offline'); }
  }
  document.getElementById('online_cancel').onclick = cancelDialog;
  dialog.addEventListener('cancel', event => { event.preventDefault(); cancelDialog(); });
  async function choose(remove, popup) {
    const turnOn = dialog.dataset.disabling !== '1';
    if (turnOn) { startedParticipation = true; loginPopup = popup; steamStep('waiting'); } else dialog.close();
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
      updateParticipationNotice(s); transitionNonce = typeof s.transition_nonce === 'string' ? s.transition_nonce : ''; serverConsentReview.hidden = s.server_consent_required !== true; enabled = s.enabled; setRankingParticipation(enabled === true && s.server_consent_required !== true && s.event_consent_pending !== true); eventReview.hidden = s.server_consent_required === true || !(enabled && s.event_consent_pending); if (turnOn) languageAllowed = true; else if (typeof s.language_shared === 'boolean') languageAllowed = s.language_shared; pending = s.state === 'delete_pending'; steamCheck.checked = s.steam_consent === true; renderSteamConnection(); renderCharacterControls(); show(s.state);
      if (turnOn) connectSteam(popup); else if (remove) sync();
    } catch (error) { if (popup) popup.close(); if (['pending_events', 'active_match', 'pending_operations', 'invalid_data', 'tracking_running'].includes(error.message)) { dialog.close(); noticeAllowed = true; show('server_transition_blocked'); } else if (['character_consent_initialization_required', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message)) { dialog.close(); noticeAllowed = true; show(error.message); } else if (error.message === 'fresh_consent_required') { dialog.close(); await settings(); } else if (turnOn && generation === loginGeneration) steamStep(error.message === 'not_configured' ? 'not_configured' : 'offline'); else show(pending ? 'delete_pending' : 'offline'); }
  }
  async function confirmExistingConsent() {
    dialog.close();
    try { await call('event-consent', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({consent:true})}); eventReview.hidden = true; await call('language-consent', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({consent:true})}); languageAllowed = true; await settings(); sync(); }
    catch (_) { eventReview.hidden = false; show('offline'); }
  }
  document.getElementById('online_keep').onclick = () => { if (dialog.dataset.action === 'steam') { dialog.close(); showDialog(true); } else choose(false); };
  document.getElementById('online_accept').onclick = () => {
    if (dialog.dataset.action === 'revalidate') return confirmExistingConsent();
    if (dialog.dataset.action === 'steam') {
      if (['success','recovery_empty','recovery_done'].includes(dialog.dataset.step)) { startedParticipation = false; recoveryMode = false; dialog.close(); return; }
      if (dialog.dataset.step === 'recovery_choose') return recoverInstallation();
      if (['waiting','code','invalid_code'].includes(dialog.dataset.step)) return confirmSteamCode();
      return connectSteam(window.open('', '_blank'));
    }
    const disabling = dialog.dataset.disabling === '1';
    const popup = disabling ? null : window.open('', '_blank');
    choose(disabling, popup);
  };

  async function finishSteamLogin() {
    ++loginGeneration; ++steamCheckGeneration; steamConnection = 'connected'; startedParticipation = false; renderSteamConnection();
    if (loginPopup) { try { loginPopup.close(); } catch (_) {} loginPopup = null; }
    document.getElementById('online_steam_code').value = '';
    if (recoveryMode) {
      const result = await call('steam-recovery');
      const select = document.getElementById('online_recovery_select'); select.replaceChildren();
      const placeholder = document.createElement('option'); placeholder.value = ''; placeholder.textContent = t('online_recovery_placeholder', 'Choisir une installation'); select.appendChild(placeholder);
      (result.installations || []).forEach(item => { const option = document.createElement('option'); option.value = item.uuid; option.textContent = item.name + ' · ' + (item.updated_at || ''); select.appendChild(option); });
      steamStep(result.installations && result.installations.length ? 'recovery_choose' : 'recovery_empty');
    } else { steamStep('success'); await sync(); }
  }

  async function confirmSteamCode() {
    const input = document.getElementById('online_steam_code');
    const accept = document.getElementById('online_accept');
    accept.disabled = true;
    try {
      const response = await fetch('/online-leaderboard/steam-confirm', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:input.value.trim()})});
      if (!response.ok) {
        const details = await response.json().catch(() => ({}));
        steamStep(['steam_account_history_conflict', 'observation_withdrawal_pending', 'observation_identity_in_use'].includes(details.error) ? details.error : response.status === 400 ? 'invalid_code' : 'offline');
        return;
      }
      await finishSteamLogin();
    } catch (error) { steamStep(['observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message) ? error.message : 'offline'); }
    finally { accept.disabled = false; }
  }

  async function recoverInstallation() {
    const select = document.getElementById('online_recovery_select');
    if (!select.value) { select.focus(); return; }
    const accept = document.getElementById('online_accept'); accept.disabled = true;
    try {
      await call('steam-recovery', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({uuid:select.value})});
      steamStep('recovery_done');
    } catch (error) { steamStep(['observation_withdrawal_pending', 'observation_identity_in_use'].includes(error.message) ? error.message : 'offline'); }
    finally { accept.disabled = false; }
  }

  // Search, ordering and pagination run on the server, with five avatars per request.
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
  // Player-provided content is available only while participation is accepted.
  let rankingContentVisible = false;
  if (rankingContent) rankingContent.hidden = false;
  let refreshPending = false, rankingFetchPending = false, rankingSyncOperations = 0, openingRetryTimer;
  function updateRefreshButton() {
    if (rankingRefresh) rankingRefresh.disabled = !rankingContentVisible || refreshPending || rankingFetchPending || rankingSyncOperations > 0;
  }
  function setRankingParticipation(allowed) {
    const changed = rankingContentVisible !== allowed;
    rankingContentVisible = allowed;
    updateRefreshButton();
    if (!allowed) {
      ++rankingRequest; rankingFetchPending = false; rankingPlayers.clear(); selectedRank = null;
      if (playerDialog) {
        if (playerDialog.open) playerDialog.close();
        const name = document.getElementById('leaderboard_player_name'); if (name) name.textContent = '';
        const avatar = document.getElementById('leaderboard_player_avatar'); if (avatar) { avatar.removeAttribute('src'); avatar.hidden = true; }
        playerDialog.querySelectorAll('[data-player-stat], #leaderboard_player_rank, #leaderboard_player_level').forEach(node => { node.textContent = '—'; });
        const steamLink = playerDialog.querySelector('.leaderboard-steam-link'); if (steamLink) { steamLink.removeAttribute('href'); steamLink.hidden = true; }
      }
      if (changed) { const table = currentTable(); if (table) table.clear().draw(); }
      rankingMessage('leaderboard_participation_required', 'Pour voir les joueurs, activez la participation dans Configuration → Classement en ligne et acceptez les conditions.');
    } else {
      rankingMessage('', '');
      if (changed && document.getElementById('menu_button_multi').classList.contains('active')) loadRanking();
    }
  }
  updateRefreshButton();
  const rankingModes = document.createElement('div');
  rankingModes.className = 'ranking-mode-tabs';
  rankingModes.setAttribute('role', 'group');
  rankingModes.innerHTML = '<button type="button" data-ranking-mode="Arena" data-online="arena" aria-pressed="true">Arène 1v1</button><button type="button" data-ranking-mode="Invasion" data-online="invasion" aria-pressed="false">Invasion</button><button type="button" data-ranking-mode="Defense" data-online="defense" aria-pressed="false">Monde envahi</button>';
  if (rankingHeader && rankingTable) rankingHeader.after(rankingModes);
  function updateRankingModeLabels() {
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
  window.createLeaderboardTableOptions = function (language) {
    const searchLabel = $('<span>').html(language?.search || 'Search').text().replace(/\s*[:：]\s*$/, '').trim();
    return {language: {...language, search:'', searchPlaceholder:searchLabel + '…'}, serverSide:true, processing:true, pageLength:10, lengthChange:true, lengthMenu:[5,10,20],
      initComplete:function () {
        document.querySelector('#table_multi_filter input')?.setAttribute('aria-label', searchLabel);
      },
      columnDefs:[{targets:3, orderable:false, searchable:false}], order:[[0,'asc']],
      ajax:async function (query, done) {
        if (!rankingContentVisible) { done({draw:query.draw, recordsTotal:0, recordsFiltered:0, data:[]}); return; }
        const request = ++rankingRequest, mode = rankingMode;
        const fields = ['rank','language','name',null,'level','score','victory','defeat','egality','ratio','combats'];
        const order = query.order && query.order[0] || {column:0, dir:'asc'};
        const pageSize = [5, 10, 20].includes(query.length) ? query.length : 10;
        const params = new URLSearchParams({mode, per_page:String(pageSize), page:String(Math.floor(query.start / pageSize) + 1), search:String(query.search.value || '').slice(0,80), sort:fields[order.column] || 'rank', direction:order.dir === 'desc' ? 'desc' : 'asc'});
        rankingFetchPending = true; updateRefreshButton(); rankingMessage('leaderboard_loading', 'Chargement du classement…');
        try {
          const result = await call('entries?' + params.toString());
          if (!rankingContentVisible || request !== rankingRequest) { done({draw:query.draw, recordsTotal:0, recordsFiltered:0, data:[]}); return; }
          if (!result || result.mode !== mode || !Array.isArray(result.entries) || result.entries.length > pageSize || !Number.isSafeInteger(result.total) || !Number.isSafeInteger(result.filtered_total) || result.total < 0 || result.filtered_total < 0 || result.filtered_total > result.total || result.page !== Number(params.get('page')) || result.per_page !== pageSize) throw Error('invalid response');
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
            return [entry.rank, languageFlag(entry.language), name, '<span class="leaderboard-avatar-frame">' + avatar + active + '</span>', escapeCell(entry.level), escapeCell(entry.score), escapeCell(stats.victory), escapeCell(stats.defeat), escapeCell(mode === 'Arena' ? stats.egality : null), escapeCell(stats.ratio == null ? null : stats.ratio + ' %'), escapeCell(stats.combats)];
          });
          if (request === rankingRequest) { rankingPlayers = players; rankingLastResponseAt = Date.now(); schedulePresenceRefresh(5 * 60 * 1000); rankingMessage('', ''); }
          done({draw:query.draw, recordsTotal:result.total, recordsFiltered:result.filtered_total, data:rows});
        } catch (_) {
          if (request === rankingRequest) { rankingPlayers.clear(); schedulePresenceRefresh(60000); rankingMessage('leaderboard_error', 'Impossible de charger le classement.'); }
          done({draw:query.draw, recordsTotal:0, recordsFiltered:0, data:[]});
        } finally { if (request === rankingRequest) { rankingFetchPending = false; updateRefreshButton(); } }
      }};
  };
  if (rankingTable) { const table = currentTable(); if (table) table.destroy(); $(rankingTable).DataTable(window.createLeaderboardTableOptions(window.currentLeaderboardLanguage)); }
  setRankingParticipation(false);
  async function loadRanking() {
    const table = currentTable();
    if (table && table.ajax) table.ajax.reload(null, true);
  }
  // Refresh presence with the existing paginated request, without starting a
  // synchronization or disturbing the manual refresh cooldown.
  function schedulePresenceRefresh(delay) {
    clearTimeout(rankingPresenceTimer);
    rankingPresenceTimer = setTimeout(refreshPresenceIfStale, delay);
  }
  function refreshPresenceIfStale() {
    const tab = document.getElementById('menu_button_multi');
    if (!rankingContentVisible || document.hidden || !tab || !tab.classList.contains('active')) return;
    if (rankingFetchPending || rankingSyncOperations || refreshPending) { schedulePresenceRefresh(10000); return; }
    const age = Date.now() - rankingLastResponseAt;
    if (rankingLastResponseAt && age >= 0 && age < 5 * 60 * 1000) { schedulePresenceRefresh(5 * 60 * 1000 - age); return; }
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
    let steamLink = playerDialog.querySelector('.leaderboard-steam-link');
    if (!steamLink) { steamLink = document.createElement('a'); steamLink.className = 'leaderboard-steam-link'; steamLink.target = '_blank'; steamLink.rel = 'noopener noreferrer'; playerDialog.querySelector('.leaderboard-player-heading').appendChild(steamLink); }
    let steamUnavailable = playerDialog.querySelector('.leaderboard-steam-unavailable');
    if (!steamUnavailable) { steamUnavailable = document.createElement('p'); steamUnavailable.className = 'leaderboard-steam-unavailable'; playerDialog.querySelector('.leaderboard-player-heading').appendChild(steamUnavailable); }
    steamLink.hidden = typeof entry.steam_id !== 'string' || !/^\d{17}$/.test(entry.steam_id) || entry.steam_id < '76561197960265729' || entry.steam_id > '76561202255233023';
    steamLink.textContent = t('steam_profile_browser', 'Ouvrir le profil Steam');
    if (!steamLink.hidden) steamLink.href = 'https://steamcommunity.com/profiles/' + entry.steam_id; else steamLink.removeAttribute('href');
    steamUnavailable.hidden = !steamLink.hidden;
    steamUnavailable.textContent = t('leaderboard_steam_not_shared', 'Ce participant n’a pas partagé son profil Steam.');
    let historyNotice = playerDialog.querySelector('.leaderboard-history-notice');
    if (!historyNotice) { historyNotice = document.createElement('p'); historyNotice.className = 'leaderboard-history-notice'; playerDialog.querySelector('.leaderboard-player-heading').appendChild(historyNotice); }
    historyNotice.hidden = entry.history_unverified !== true;
    historyNotice.textContent = t('online_history_unverified', 'Ce score comprend un historique antérieur non vérifié.');
    document.getElementById('leaderboard_player_rank').textContent = entry.rank;
    document.getElementById('leaderboard_player_level').textContent = entry.level ?? '—';
    const avatar = document.getElementById('leaderboard_player_avatar');
    const validAvatar = typeof entry.avatar === 'string' && entry.avatar.length <= 280000 && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(entry.avatar);
    avatar.hidden = !validAvatar; document.getElementById('leaderboard_player_no_avatar').hidden = validAvatar;
    if (validAvatar) avatar.src = entry.avatar; else avatar.removeAttribute('src');
    const values = {victories:stats.victory, defeats:stats.defeat, draws:rankingMode === 'Arena' ? stats.egality : null, fights:stats.combats, rate:stats.ratio == null ? '—' : stats.ratio + ' %', score:entry.score, 'win-streak':stats.maxVictory, 'loss-streak':stats.maxDefeat, 'no-result':stats.noResult, 'opponent-left':stats.fight_exit, abandons:stats.abandon, 'connection-errors':stats.connexionError, 'game-closed':stats.gameExit};
    playerDialog.querySelectorAll('[data-player-stat]').forEach(node => { node.textContent = values[node.dataset.playerStat] ?? '—'; });
    const ranks = visibleRanks(), index = ranks.indexOf(rank);
    playerDialog.querySelector('.leaderboard-player-prev').disabled = index <= 0;
    playerDialog.querySelector('.leaderboard-player-next').disabled = index < 0 || index >= ranks.length - 1;
    if (!playerDialog.open) playerDialog.showModal();
  }
  function navigatePlayer(offset) {
    const ranks = visibleRanks(), index = ranks.indexOf(selectedRank);
    if (index >= 0 && ranks[index + offset] != null) showPlayer(ranks[index + offset]);
  }
  if (rankingTable) {
    $(rankingTable).on('draw.dt', function () {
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
    await loadRanking(!enabled);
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
    noticeAllowed = true; updateRankingModeLabels(); loadRanking();
  });
  const mainMenu = document.querySelector('.main-menu');
  if (mainMenu) mainMenu.addEventListener('click', event => {
    const item = event.target.closest('li');
    if (!item || item.classList.contains('character-menu')) return;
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
  document.getElementById('menu_button_multi').addEventListener('click', () => {
    if (document.getElementById('menu_button_multi').classList.contains('active')) {
      const openingEpoch = noticeEpoch;
      rankingSyncOperations++;
      updateRefreshButton();
      loadRanking(false);
      const synchronizeOpening = async () => {
        if (enabled && openingEpoch === noticeEpoch && document.getElementById('menu_button_multi').classList.contains('active')) {
          const result = await sync(true, true);
          if (result && result.state === 'success' && openingEpoch === noticeEpoch && document.getElementById('menu_button_multi').classList.contains('active')) await loadRanking(false);
          else if (result && result.state === 'rate_limited' && openingEpoch === noticeEpoch) {
            openingRetryTimer = setTimeout(synchronizeOpening, Math.max(250, Number(result.retry_after_ms) || 10000));
          }
        }
      };
      initialSettings.then(synchronizeOpening).finally(() => { rankingSyncOperations--; updateRefreshButton(); });
    }
  });
  document.addEventListener('ui-language-change', () => { if (activeState) show(activeState); if (dialog.open && dialog.dataset.action === 'steam') renderSteamStepText(dialog.dataset.step); else if (dialog.open && ['participation', 'revalidate'].includes(dialog.dataset.action)) renderConsentText(dialog.dataset.disabling === '1'); updateRankingModeLabels(); if (rankingStatusKey) rankingMessage(rankingStatusKey, rankingStatusKey === 'leaderboard_loading' ? 'Chargement du classement…' : rankingStatusKey === 'leaderboard_participation_required' ? 'Pour voir les joueurs, activez la participation dans Configuration → Classement en ligne et acceptez les conditions.' : 'Impossible de charger le classement.', rankingLoading); else renderNotice(); });
  window.addEventListener('focus', () => { if (supportsObservation && enabled && !(dialog.open && dialog.dataset.action === 'steam')) refreshSteamConnection(); });
  // This separate, read-only endpoint remains available when ranking routes
  // are suspended. It never changes local scores or the saved identities.
  fetch('/local-migration-status', {cache:'no-store'}).then(response => response.ok ? response.json() : null).then(result => {
    if (!result || !['legacy_local_migration_pending', 'legacy_local_migration_unverifiable'].includes(result.state)) return;
    migrationPending = true;
    localMigrationNotice.dataset.online = result.state;
    rankingMigrationNotice.dataset.online = result.state;
    localMigrationNotice.hidden = false;
    rankingMigrationNotice.hidden = false;
    section.querySelectorAll(':scope > *').forEach(node => { if (node !== localMigrationNotice) node.inert = true; });
    [dialog, characterDialog, richDialog].forEach(node => { if (node.open) node.close(); });
    participationNotice.hidden = true;
    rankingModes.inert = true;
    setRankingParticipation(false);
    rankingMessage('', '');
    translate();
  }).catch(() => {});
  const initialSettings = settings(false);
  initialSettings.then(s => {
    if (s && (s.language_consent_pending || s.event_consent_pending)) setTimeout(() => { if (enabled && !document.querySelector('dialog[open]')) showDialog(false, true); }, 1000);
    if (s && s.state === 'syncing' && !busy) {
      busy = true;
      watchSync(s).catch(() => show('offline')).finally(() => { busy = false; });
    }
  });
})();

/**
 * Campaign roster page: move units between lances (and within a lance) to organise them,
 * by dragging or from each unit's menu. Posts each move to the URL given by #rosterContext.
 */
(function () {
    'use strict';

    const ctx = document.getElementById('rosterContext');
    if (!ctx) return;

    const csrf = document.querySelector('meta[name="csrf-token"]').getAttribute('content');
    const moveUrl = ctx.dataset.moveUrl;

    // Moves are saved one at a time, in the order they were made.
    let saving = Promise.resolve();
    let failed = false;

    function fail(message) {
        failed = true;
        alert(message);
        location.reload();
    }

    function saveMove(body) {
        saving = saving.then(() => {
            if (failed) return undefined;
            return fetch(moveUrl, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                body: JSON.stringify(body),
            })
                .then((response) => response.json().catch(() => ({ success: false })))
                .then((data) => {
                    if (!data.success) fail(data.error || 'Could not move the unit');
                })
                .catch(() => fail('Network error moving the unit'));
        });
    }

    function units(list) {
        return Array.from(list.querySelectorAll('.roster-unit'));
    }

    function refreshList(list) {
        const rows = units(list);
        const pv = rows.reduce((sum, row) => sum + Number(row.dataset.pv || 0), 0);
        const card = list.closest('.roster-lance');
        const countEl = card?.querySelector('[data-lance-count]');
        const pvEl = card?.querySelector('[data-lance-pv]');
        if (countEl) countEl.textContent = `${rows.length} unit${rows.length === 1 ? '' : 's'}`;
        if (pvEl) pvEl.textContent = String(pv);

        // A lance can only be deleted while it is empty.
        const deleteBtn = card?.querySelector('.lance-delete-btn');
        if (deleteBtn) {
            deleteBtn.disabled = rows.length > 0;
            const wrap = deleteBtn.closest('[data-delete-wrap]');
            if (wrap) {
                if (rows.length > 0) wrap.title = "Move this lance's units elsewhere to delete it";
                else wrap.removeAttribute('title');
            }
        }

        let placeholder = list.querySelector('.roster-empty');
        if (rows.length === 0 && !placeholder) {
            placeholder = document.createElement('li');
            placeholder.className = 'list-group-item text-muted text-center roster-empty';
            placeholder.textContent = 'Drop units here';
            list.appendChild(placeholder);
        } else if (rows.length > 0 && placeholder) {
            placeholder.remove();
        }
    }

    function refreshTotals() {
        const all = document.querySelectorAll('.roster-list .roster-unit');
        const pv = Array.from(all).reduce((sum, row) => sum + Number(row.dataset.pv || 0), 0);
        const totalEl = document.getElementById('rosterTotalPv');
        const countEl = document.getElementById('rosterTotalUnits');
        if (totalEl) totalEl.textContent = String(pv);
        if (countEl) countEl.textContent = String(all.length);
    }

    // Offer only the menu moves that would change something.
    function refreshMenus() {
        document.querySelectorAll('.roster-list').forEach((list) => {
            const rows = units(list);
            rows.forEach((row, index) => {
                row.querySelector('[data-move="up"]').disabled = index === 0;
                row.querySelector('[data-move="down"]').disabled = index === rows.length - 1;
                row.querySelectorAll('[data-move-to]').forEach((button) => {
                    button.disabled = button.dataset.moveTo === list.dataset.lanceId;
                });
            });
        });
    }

    // The unit is already in its new place on the page; update the counts and save it.
    function commitMove(item, from, target) {
        const body = {
            unit_id: Number(item.dataset.unitId),
            lance_id: target.dataset.lanceId ? Number(target.dataset.lanceId) : null,
            ordered_ids: units(target).map((row) => Number(row.dataset.unitId)),
        };
        refreshList(from);
        refreshList(target);
        refreshTotals();
        refreshMenus();
        saveMove(body);
    }

    document.addEventListener('click', (event) => {
        const button = event.target.closest('[data-move], [data-move-to]');
        if (!button) return;
        const item = button.closest('.roster-unit');
        const from = item.closest('.roster-list');
        let target = from;
        if (button.dataset.move === 'up') {
            from.insertBefore(item, item.previousElementSibling);
        } else if (button.dataset.move === 'down') {
            from.insertBefore(item.nextElementSibling, item);
        } else {
            target = document.querySelector(`.roster-list[data-lance-id="${button.dataset.moveTo}"]`);
            target.appendChild(item);
        }
        commitMove(item, from, target);

        const lane = target.closest('.roster-lance').querySelector('h5').textContent.trim();
        const name = item.querySelector('strong').textContent.trim();
        const place = units(target).indexOf(item) + 1;
        document.getElementById('rosterAnnouncer').textContent = `${name} moved to ${lane}, position ${place}`;
        // Keyboard users stay on the unit they moved.
        item.querySelector('[data-bs-toggle="dropdown"]').focus();
    });

    refreshMenus();

    if (typeof Sortable === 'undefined') return;
    document.querySelectorAll('.roster-list').forEach((list) => {
        new Sortable(list, {
            group: 'roster',
            animation: 150,
            handle: '.roster-grip',
            draggable: '.roster-unit',
            onEnd(evt) {
                commitMove(evt.item, evt.from, evt.to);
            },
        });
    });
})();

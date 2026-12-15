/*
#   Copyright 2019 NEC Corporation
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#   Unless required by applicable law or agreed to in writing, software
#   distributed under the License is distributed on an "AS IS" BASIS,
#   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#   See the License for the specific language governing permissions and
#   limitations under the License.
*/

$(function(){

    let current_workspaces = [];

    CommonAuth.onAuthSuccess(() => {
        const ui = new CommonUi(`#container`);
        ui.contentTabEvent();   // 「一覧」「同期管理」タブの切り替え
        maintenanceMode();
        load_main();
    });

    function load_main() {
        Promise.all([
            // Load Common Contents
            loadCommonContents(),

            // get Workspace List
            call_api_promise_get_workspaces(),

        ]).then(function(results) {
            // Display Menu
            displayMenu('menu_workspace');
            // Display Topic Path
            displayTopicPath([
                {"text": getText("000-82001", "ワークスペース一覧"), "href": location_conf.href.workspaces.list.replace(/{organization_id}/g, CommonAuth.getRealm()) }
            ]);

            display_main(results[1].data);
            $('#reload_copy_list').off('click').on('click', () => load_copy_list());
            render_copy_interval_select();
            load_copy_list();
            finish_onload_progress();
            enabled_button();
        }).catch((e) => {
            console.log('[ERROR] load_main catch');
            finish_onload_progress_at_error();
            if(typeof e != "undefined") console.log(e);
            return;
        });
    }

    function call_api_promise_get_workspaces() {
        return call_api_promise({
            type: "GET",
            url: api_conf.api.workspaces.get.replace(/{organization_id}/g, CommonAuth.getRealm()),
            headers: {
                Authorization: "Bearer " + CommonAuth.getToken(),
            },
            contentType: "application/json",
            dataType: "json",
        });
    }

    function display_main(workspaces) {
        console.log("[CALL] display_main");
        current_workspaces = workspaces;   // 同期モーダルに渡す

        //
        // display new workspace button
        //
        if (CommonAuth.hasAuthority(RolesCommon.ORG_AUTH_WS_MAINTE)) {
            $('#new_workspace').css('display','');
            $('#new_workspace').off('click').on('click',() => {
                window.location = location_conf.href.workspaces.new.replace(/{organization_id}/g, CommonAuth.getRealm());
            });

            //
            // display copy workspace button
            //
            $('#copy_workspace').css('display','');
            $('#copy_workspace').off('click').on('click',() => {
                WorkspaceCopy.open(current_workspaces, () => {
                    // 同期処理の登録後、ワークスペース一覧(新規作成した同期先を反映)と同期履歴を更新し、同期管理タブを表示する
                    call_api_promise_get_workspaces().then((result) => {
                        display_main(result.data);
                        enabled_button();
                    }).catch(() => {}).finally(() => {
                        load_copy_list();
                    });
                    $('.contentMenuLink[href="#copyList"]').trigger('click');
                });
            });
        }

        //
        // display workspace list
        //
        if ( workspaces.length == 0 ) {
            $("#workspace_list .notfound").css('display', '');
            $("#workspace_list .datarow").remove();
        } else {
            $("#workspace_list .notfound").css('display', 'none');
            $("#workspace_list .datarow").remove();

            //
            // sort workspace list
            //
            const sortKey = 'name'; // ワークスペース名
            const sortreverse = 1;  // 昇順
            workspaces.sort(function(a, b){
                const as = a[sortKey].toLowerCase(), bs = b[sortKey].toLowerCase();
                if ( as < bs ) {
                    return sortreverse * -1;
                } else if ( as > bs ) {
                    return sortreverse * 1;
                } else {
                    return 0;
                }
            });

            //
            // display workspace list
            //
            const row_template = $('#workspace_list .datarow-template').clone(true).removeClass('datarow-template').addClass('datarow').prop('outerHTML');
            let html='';
            for(var row of workspaces) {
                html += row_template
                    .replace(/\${workspace_id}/g, fn.cv(row.id,'',true))
                    .replace(/\${workspace_name}/g, fn.cv(row.name,'',true))
                    .replace(/\${workspace_description}/g, fn.cv(row.informations.description,'',true))
                    .replace(/\${last_update_date_time}/g, fn.date(new Date(row.last_update_timestamp),'yyyy/MM/dd HH:mm:ss'));
            }
            $("#workspace_list tbody").append(html);
            $("#workspace_list .datarow").css('display', '');

            $('#workspace_list .to_detail').on('click', function() {
                let workspace_id = $(this).attr('data-id');
                window.location = location_conf.href.workspaces.detail.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id);
            });
            $('#workspace_list .btn_ita').on('click', function() {
                let workspace_id = $(this).attr('data-id');
                window.location = location_conf.href.workspaces.ita.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id);
            });

            $('#workspace_list .button_edit_workspace').on('click', function() {
                let workspace_id = $(this).attr('data-id');
                window.location = location_conf.href.workspaces.edit.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id);
            });

            $('#workspace_list .button_delete_workspace').on('click', function() {
                confirm_delete($(this).attr('data-id'), $(this).attr('data-name'));
            })
        }
    }

    //
    // 同期管理タブ
    //
    // 多言語ファイルは動的に読み込まれるため、文言は表示時に getText で取得する
    const copy_mode_text = (v) => ({'1': getText("000-82076", "環境移行"), '2': getText("000-82077", "時刻指定")})[v];
    const copy_discard_text = (v) => ({'1': getText("000-82078", "廃止を含む"), '2': getText("000-82079", "廃止を除く")})[v];
    const copy_journal_text = (v) => ({'1': getText("000-82081", "履歴あり"), '2': getText("000-82082", "履歴なし")})[v];

    // 同期管理の自動更新(ポーリング): 更新間隔(無し/5秒/10秒)をユーザが選べる。
    // 間隔が「無し」以外で、処理が終わっていない履歴(実行待ち/エクスポート中/エクスポート完了/インポート中)がある間、
    // 一定間隔で履歴を再取得する。すべて終了したら止める。自動更新中は、間隔選択ボタンの中のスピナーが回転する。
    const COPY_INTERVALS = [0, 5000, 10000];   // msec  0 は自動更新しない
    const copy_interval_label = (msec) => msec === 0 ? getText("000-82095", "無し") : `${msec / 1000}${getText("000-82096", "秒")}`;
    const COPY_INTERVAL_STORAGE_NAME = 'workspace_copy_interval_msec';
    let copy_interval_msec = (() => {
        const v = Number(localStorage.getItem(COPY_INTERVAL_STORAGE_NAME));
        return COPY_INTERVALS.includes(v) && localStorage.getItem(COPY_INTERVAL_STORAGE_NAME) !== null ? v : 5000;
    })();
    let copy_polling_timer = null;
    let copy_has_in_progress = false;   // 直近に取得した履歴に、処理が終わっていないものがあるか

    /** 自動更新のタイマーを、現在の間隔と履歴の状態に合わせる */
    function update_copy_polling() {
        clearTimeout(copy_polling_timer);
        const active = copy_interval_msec > 0 && copy_has_in_progress;
        // 自動更新中は、間隔選択ボタンの中のスピナーを回転表示する
        $('#copy_interval_container .eventFlowSelectButton').toggleClass('copyAutoUpdating', active);
        if (active) {
            copy_polling_timer = setTimeout(load_copy_list, copy_interval_msec);
        }
    }

    /** 更新間隔の選択(ITAのOASEイベントフロー画面と同じ見た目: ボタン + ラジオ選択のリスト) */
    function render_copy_interval_select() {
        const text = copy_interval_label;
        const items = COPY_INTERVALS.map((msec) =>
            `<li class="eventFlowIntervalSelectItem"><div class="radioTextWrap defaultRadioTextWrap">` +
            `<input type="radio" class="radioText eventFlowIntervalSelectRadio" name="copy_interval" value="${msec}" id="copy_interval_${msec}" ${msec === copy_interval_msec ? 'checked' : ''}>` +
            `<label for="copy_interval_${msec}" class="radioTextLabel"><span class="radioTextMark"></span><span class="radioTextText">${copy_interval_label(msec)}</span></label></div></li>`
        ).join('');
        const $container = $('#copy_interval_container');
        $container.html(
            '<div class="eventFlowIntervalSelect eventFlowSelectWrap">' +
                '<button type="button" class="eventFlowIntervalSelectButton eventFlowSelectButton">' +
                    `<span class="copyAutoUpdateSpinner"></span><span class="eventFlowIntervalSelectName">${getText("000-82094", "自動更新")}</span><span class="eventFlowIntervalSelectNumber">${text(copy_interval_msec)}</span>` +
                '</button>' +
                `<div class="eventFlowIntervalSelectListBlock eventFlowOpenBlock"><ul class="eventFlowIntervalSelectList">${items}</ul></div>` +
            '</div>');

        const $button = $container.find('.eventFlowSelectButton'),
              $block = $container.find('.eventFlowOpenBlock'),
              $win = $(window);
        const close = () => {
            $win.off('pointerdown.copyIntervalSelect');
            $button.removeClass('open');
            $block.hide();
        };
        $button.on('click', () => {
            if ($button.hasClass('open')) {
                close();
            } else {
                $button.addClass('open');
                $block.show();
                // リストの外側をクリックしたら閉じる
                $win.on('pointerdown.copyIntervalSelect', (e) => {
                    if (!$(e.target).closest($container.find('.eventFlowSelectWrap')).length) close();
                });
            }
        });
        $container.find('.eventFlowIntervalSelectRadio').on('change', function() {
            copy_interval_msec = Number($(this).val());
            localStorage.setItem(COPY_INTERVAL_STORAGE_NAME, String(copy_interval_msec));
            $container.find('.eventFlowIntervalSelectNumber').text(text(copy_interval_msec));
            update_copy_polling();
            close();
        });
    }

    function load_copy_list() {
        clearTimeout(copy_polling_timer);
        $("#reload_copy_list").prop('disabled', true);
        return WorkspaceCopy.getHistory().then((result) => {
            display_copy_list(result.data);
            copy_has_in_progress = result.data.some((h) => WorkspaceCopy.isInProgress(h.status));
            update_copy_polling();
        }).finally(() => {
            $("#reload_copy_list").prop('disabled', false);
        });
    }

    function display_copy_list(history) {
        const wsName = (id) => {
            const w = current_workspaces.find((x) => x.id === id);
            return WorkspaceCopy.label(id, w ? w.name : '');   // 「ID (名称)」形式(同期機能の画面と共通)
        };
        // 先頭列は一覧と同じ tBodyTh を付ける(行の左側の枠線と、行見出し色のため)
        const td = (v, align, cls = 'tBodyTd td') => `<td class="${cls}"><div class="ci" style="text-align:${align || 'left'};">${v}</div></td>`;
        const date = (ts) => fn.date(new Date(ts), 'yyyy/MM/dd HH:mm:ss');

        $("#copy_list .datarow").remove();
        $("#copy_list .notfound").css('display', history.length == 0 ? '' : 'none');

        let html = '';
        for (const h of history) {
            html += '<tr class="tBodyTr tr datarow">' +
                td(`<button type="button" data-action="history" class="itaButton button copy_history_button" style="white-space:nowrap;" data-index="${history.indexOf(h)}"><span class="inner"><span class="icon icon-history" style="margin-right:4px;"></span><span>${getText("000-82101", "履歴")}</span></span></button>`, 'center', 'tBodyTh tBodyTd td') +
                td(fn.cv(h.execution_no, '', true), 'center') +
                td(fn.cv(h.status, '', true), 'center') +
                td(wsName(h.source_workspace_id)) +
                td(wsName(h.target_workspace_id)) +
                td(`<button type="button" class="itaButton button copy_menu_button" style="white-space:nowrap;" data-index="${history.indexOf(h)}"><span class="inner"><span class="icon icon-menuList" style="margin-right:4px;"></span><span>${getText("000-82097", "メニュー")}</span></span></button>`, 'center') +
                td(copy_mode_text(h.mode), 'center') +
                td(copy_discard_text(h.abolished_type), 'center') +
                td(copy_journal_text(h.journal_type), 'center') +
                td(fn.cv(h.specified_timestamp, '', true), 'center') +
                td(fn.cv(h.user, '', true)) +
                td(date(h.started_at), 'center') +
                td(`<span style="white-space:pre-wrap;">${fn.cv(h.note, '', true)}</span>`) +
                td(date(h.updated_at), 'center') +
                '</tr>';
        }
        $("#copy_list tbody").append(html);

        // 履歴ボタン: 同期の変更履歴をモーダルで表示する
        $('#copy_list .copy_history_button').on('click', function() {
            show_copy_history(history[Number($(this).attr('data-index'))]);
        });

        // メニューボタン: 同期したメニューの一覧をモーダルで表示する
        $('#copy_list .copy_menu_button').on('click', function() {
            show_copy_menus(history[Number($(this).attr('data-index'))]);
        });
    }

    /** 同期の変更履歴(ジャーナル)のモーダル表示 */
    function show_copy_history(h) {
        const wsName = (id) => {
            const w = current_workspaces.find((x) => x.id === id);
            return WorkspaceCopy.label(id, w ? w.name : '');
        };
        const th = (id, text, w) => `<th class="tHeadTh th"${w ? ` width="${w}"` : ''}><div class="ci">${getText(id, text)}</div></th>`;
        const date = (ts) => ts ? fn.date(new Date(ts), 'yyyy/MM/dd HH:mm:ss') : '';

        const dialog = new Dialog({
            mode: 'modeless',
            position: 'center',
            width: 'auto',
            header: { title: `${getText("000-82101", "履歴")} (${fn.cv(h.execution_no, '', true)})` },
            footer: { button: { close: { text: getText("000-80011", "閉じる"), action: "normal" } } },
        },
        {
            close: () => dialog.close(),
        });
        dialog.open(`<div class="alertMessage"><div class="nowLoading copyHistoryLoading" role="status" aria-label="${getText("000-82086", "読み込み中...")}" style="min-width:320px; min-height:32px;"></div></div>`);

        WorkspaceCopy.getJournal(h.execution_no).then((result) => {
            const rows = result.data;
            const head = '<thead class="thead"><tr class="tHeadTr tr">' +
                th("000-82102", "履歴No.", "90px") + th("000-82103", "履歴日時", "160px") + th("000-82104", "操作", "90px") +
                th("000-82031", "ステータス", "90px") + th("000-82032", "同期元") + th("000-82033", "同期先") +
                th("000-82034", "モード", "90px") + th("000-82035", "廃止情報", "100px") + th("000-82036", "履歴情報", "100px") +
                th("000-82037", "指定時刻", "140px") + th("000-82038", "実行ユーザ", "110px") +
                th("000-82039", "開始日時", "160px") +
                th("000-82100", "備考", "160px") + th("000-82040", "最終更新日時", "160px") +
                '</tr></thead>';
            const body = rows.length == 0
                ? `<tr class="tBodyTr tr"><td class="tBodyTh th" colspan="14" height="50px"><div class="ci" style="text-align:center;">${getText("000-82105", "履歴がありません")}</div></td></tr>`
                : rows.map((r, i) => {
                    // 1つ古い履歴(rowsは新しい順)と比較し、値が異なる項目は journalChange クラスで色を変える。最古の履歴は比較対象が無いので変えない
                    const prev = rows[i + 1];
                    const c = (field) => (prev && String(r[field] ?? '') !== String(prev[field] ?? '')) ? ' journalChange' : '';
                    const cell = (v, field, align, cls = 'tBodyTd td') => `<td class="${cls}"><div class="ci${field ? c(field) : ''}" style="text-align:${align || 'left'};">${v}</div></td>`;
                    return '<tr class="tBodyTr tr">' +
                        cell(fn.cv(r.journal_seq_no, '', true), null, 'center', 'tBodyTh tBodyTd td') +
                        cell(date(r.journal_reg_datetime), null, 'center') +
                        cell(fn.cv(r.journal_action_class, '', true), null, 'center') +
                        cell(fn.cv(r.status, '', true), 'status', 'center') +
                        cell(wsName(r.source_workspace_id), 'source_workspace_id') +
                        cell(wsName(r.target_workspace_id), 'target_workspace_id') +
                        cell(copy_mode_text(r.mode), 'mode', 'center') +
                        cell(copy_discard_text(r.abolished_type), 'abolished_type', 'center') +
                        cell(copy_journal_text(r.journal_type), 'journal_type', 'center') +
                        cell(fn.cv(r.specified_timestamp, '', true), 'specified_timestamp', 'center') +
                        cell(fn.cv(r.user, '', true), 'user') +
                        cell(date(r.started_at), 'started_at', 'center') +
                        cell(`<span style="white-space:pre-wrap;">${fn.cv(r.note, '', true)}</span>`, 'note') +
                        cell(date(r.updated_at), 'updated_at', 'center') +
                        '</tr>';
                }).join('');
            $(dialog.$.dbody).find('.alertMessage').html(
                `<div class="tableBody" style="max-height:500px; overflow:auto;"><table class="table" style="width:auto;">${head}<tbody class="tbody">${body}</tbody></table></div>`);
        }).catch(() => {
            $(dialog.$.dbody).find('.alertMessage').empty();
        });
    }

    /** 同期したメニュー一覧のモーダル表示 */
    function show_copy_menus(h) {
        const menus = Array.isArray(h.menu) ? h.menu : [];
        const name = (m) => (m !== null && typeof m === 'object') ? (m.menu_name || m.menu_name_rest || '') : m;
        const body = menus.length == 0
            ? `<p>${getText("000-82099", "同期したメニューがありません")}</p>`
            : '<ul style="list-style:disc; padding-left:20px; max-height:400px; overflow-y:auto;">' +
              menus.map((m) => `<li style="color:var(--mainColor100);"><span style="color:initial;">${fn.cv(name(m), '', true)}</span></li>`).join('') + '</ul>';
        // alertMessage は本文の左右に30pxの余白が付くため、余白なしで専用のダイアログを開く
        const dialog = new Dialog({
            mode: 'modeless',
            position: 'center',
            width: 'auto',
            header: { title: getText("000-82098", "同期したメニュー") },
            footer: { button: { close: { text: getText("000-80011", "閉じる"), action: "normal" } } },
        },
        {
            close: () => dialog.close(),
        });
        dialog.open(`<div class="alertMessage">${body}</div>`);
    }

    function confirm_delete(workspace_id, workspace_name) {
        console.log("[CALL] confirm_delete");

        deleteConfirmMessage(
            getText("000-80017", "実行確認"),
            getText("000-82005", "以下のワークスペースを削除してよろしいですか？"),
            workspace_id,
            getText("000-82006", "削除したワークスペースへのアクセスは以降一切できなくなります。"),
            CommonAuth.getRealm() + "/" + workspace_id,
            () => {
                disabled_button();
                show_progress();

                // APIを呼出す
                call_api_promise({
                    type: "DELETE",
                    url: api_conf.api.workspaces.delete.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id),
                    headers: {
                        Authorization: "Bearer " + CommonAuth.getToken(),
                    },
                }).then(() => {
                    // 一覧の再取得
                    return call_api_promise_get_workspaces();
                }).then((result) => {
                    // 一覧の再描画
                    display_main(result.data);
                    enabled_button();
                    hide_progress();
                    alertMessage(getText("000-80018", "処理結果"), getText("000-82007", "ワークスペースを削除しました。"));
                }).catch(() => {
                    enabled_button();
                    hide_progress();
                });
            }
        );
    }

    function disabled_button() {
        $("#new_workspace").prop('disabled', true);
        $("#copy_workspace").prop('disabled', true);
        $("#workspace_list button").prop('disabled', true);
        $("#workspace_list .btn_ita").css('cursor', 'not-allowed');
    }

    function enabled_button() {
        $("#new_workspace").prop('disabled', false);
        $("#copy_workspace").prop('disabled', false);

        const accessibleWorkspaces = CommonAuth.getAccessibleWorkspaces();
        $('#workspace_list .btn_ita').each(function(index, element) {
            let $element = $(element);
            if(accessibleWorkspaces.indexOf($element.attr('data-id')) !== -1) {
                $element.prop('disabled', false);
                $element.css('cursor', '');
            } else {
                $element.prop('disabled', true);
                $element.css('cursor', 'not-allowed');
            }
        });

        const adminWorkspaces = CommonAuth.getAdminWorkspaces();
        $('#workspace_list .button_delete_workspace').each(function(index, element) {
            let $element = $(element);
            if(CommonAuth.hasAuthority(RolesCommon.ORG_AUTH_WS_MAINTE)) {
                $element.prop('disabled', false);
                return;
            }
            if(adminWorkspaces.indexOf($element.attr('data-id')) !== -1) {
                $element.prop('disabled', false);
            } else {
                $element.prop('disabled', true);
                $element.css('cursor', 'not-allowed');
            }
        });

        $('#workspace_list .button_edit_workspace').each(function(index, element) {
            let $element = $(element);
            if(CommonAuth.hasAuthority(RolesCommon.ORG_AUTH_WS_MAINTE)) {
                $element.prop('disabled', false);
                return;
            }
            if(adminWorkspaces.indexOf($element.attr('data-id')) !== -1) {
                $element.prop('disabled', false);
            } else {
                $element.prop('disabled', true);
                $element.css('cursor', 'not-allowed');
            }
        });
    }
});

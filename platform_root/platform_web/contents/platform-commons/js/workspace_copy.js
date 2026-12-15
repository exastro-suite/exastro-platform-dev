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

/**
 * ワークスペース同期 モーダル
 *
 *   STEP1: 同期元ワークスペースの選択
 *   STEP2: 同期先ワークスペースの選択(1つだけ。表の先頭の「新規作成」行を選んで入力すると新規ワークスペースに同期できる)
 *   STEP3: 同期するメニューの選択 → 決定でワークスペース作成(新規分) → 同期処理の登録
 *
 * TODO: 画面文言の多言語化(getTextのID採番)は未対応。
 */
const WorkspaceCopy = (function() {

    const WS_ID_PATTERN = /^[a-zA-Z0-9_-]{1,36}$/;
    // 多言語ファイルは動的に読み込まれるため、文言は参照時に getText で取得する(getter)
    const STEP_TITLES = {
        get 1() { return getText("000-82048", "同期元ワークスペースの選択"); },
        get 2() { return getText("000-82049", "同期先ワークスペースの選択"); },
        get 3() { return getText("000-82050", "同期するメニューの選択"); },
    };

    ////////////////////////////////////////////////////////////////////////////////
    //   同期管理のステータス
    //   実行待ち → エクスポート中 → エクスポート完了 → インポート中 → インポート完了
    //   エクスポート/インポートが異常終了した場合は「…完了(異常)」で終了する。
    ////////////////////////////////////////////////////////////////////////////////
    const STATUS = {
        get WAITING() { return getText("000-82041", "実行待ち"); },
        get EXPORTING() { return getText("000-82042", "エクスポート中"); },
        get EXPORTED() { return getText("000-82043", "エクスポート完了"); },
        get EXPORT_ERROR() { return getText("000-82044", "エクスポート完了（異常）"); },
        get IMPORTING() { return getText("000-82045", "インポート中"); },
        get IMPORTED() { return getText("000-82046", "インポート完了"); },
        get IMPORT_ERROR() { return getText("000-82047", "インポート完了（異常）"); },
    };
    /** 処理が終わっていない(今後ステータスが変わる)ステータスか。同期管理の自動更新(ポーリング)の対象 */
    const isInProgress = (status) => [STATUS.WAITING, STATUS.EXPORTING, STATUS.EXPORTED, STATUS.IMPORTING].includes(status);

    ////////////////////////////////////////////////////////////////////////////////
    //   API
    ////////////////////////////////////////////////////////////////////////////////
    const orgUrl = (url) => url.replace(/{organization_id}/g, CommonAuth.getRealm());
    const authHeaders = () => ({ Authorization: "Bearer " + CommonAuth.getToken() });

    /**
     * 同期元ワークスペースのメニュー一覧取得
     * ITAのメニューエクスポート画面と同じAPI(/ita/menu/export/info/)を呼ぶ。
     * 返るのは、呼び出したユーザーのロールでエクスポート可能なメニューのみ。
     * @returns {Promise<Array>} menu_groups(ITAのレスポンスのdata.menu_groups)
     */
    function get_menus(workspace_id) {
        return call_api_promise({
            type: "GET",
            url: orgUrl(api_conf.api.workspaces.ita.menu_export_info).replace(/{workspace_id}/g, workspace_id),
            headers: authHeaders(),
            contentType: "application/json",
            dataType: "json",
        }).then((result) => result.data.menu_groups);
    }

    /** ワークスペース作成 */
    function create_workspace(workspace) {
        return call_api_promise({
            type: "POST",
            url: orgUrl(api_conf.api.workspaces.post),
            headers: authHeaders(),
            data: JSON.stringify(workspace),
            contentType: "application/json",
            dataType: "json",
        });
    }

    /** 同期処理の登録(ワークスペース間の同期の登録)。実処理はバックエンドで非同期に行われ、画面では待たない */
    function request_copy(request) {
        return call_api_promise({
            type: "POST",
            url: orgUrl(api_conf.api.workspaces.sync.post),
            headers: authHeaders(),
            data: JSON.stringify(request),
            contentType: "application/json",
            dataType: "json",
        }, null, [202]);
    }

    /** APIのステータスコード → 表示用ステータス */
    // 読み込み時に値が固定されないよう、参照時に STATUS(getter)から取得する
    const statusByCode = (code) => ({
        '1': STATUS.WAITING,
        '2': STATUS.EXPORTING,
        '3': STATUS.EXPORTED,
        '4': STATUS.EXPORT_ERROR,
        '5': STATUS.IMPORTING,
        '6': STATUS.IMPORTED,
        '7': STATUS.IMPORT_ERROR,
    })[code];

    /** APIの同期情報 → 画面で使う項目名 */
    const toRow = (h) => ({
        execution_no: h.sync_id,
        status: statusByCode(h.status) || h.status,
        source_workspace_id: h.from_workspace_id,
        target_workspace_id: h.to_workspace_id,
        menu: h.menu,
        mode: h.mode,
        specified_timestamp: h.specified_timestamp,
        abolished_type: h.abolished_type,
        journal_type: h.journal_type,
        user: h.execution_user,
        note: h.note,
        started_at: h.register_timestamp,
        updated_at: h.last_update_timestamp,
        journal_seq_no: h.journal_seq_no,
        journal_reg_datetime: h.journal_reg_datetime,
        journal_action_class: h.journal_action_class,
    });

    /** 同期履歴の取得(新しい順)。画面で使う項目名に変換して返す */
    function get_history() {
        return call_api_promise({
            type: "GET",
            url: orgUrl(api_conf.api.workspaces.sync.get),
            headers: authHeaders(),
            contentType: "application/json",
            dataType: "json",
        }).then((result) => ({ data: result.data.map(toRow) }));
    }

    /** 同期の変更履歴(ジャーナル)の取得(新しい順) */
    function get_journal(sync_id) {
        return call_api_promise({
            type: "GET",
            url: orgUrl(api_conf.api.workspaces.sync.journal).replace(/{sync_id}/g, encodeURIComponent(sync_id)),
            headers: authHeaders(),
            contentType: "application/json",
            dataType: "json",
        }).then((result) => ({ data: result.data.map(toRow) }));
    }

    ////////////////////////////////////////////////////////////////////////////////
    //   ワークスペースの表示形式(同期機能の画面で共通)
    //   「ID (名称)」で表示する。名称が無い/IDと同じ場合はIDのみ。表の中のID列・名称列は対象外。
    ////////////////////////////////////////////////////////////////////////////////
    function wsLabel(id, name) {
        const e = (v) => fn.cv(v, '', true);
        return (!name || name === id) ? e(id) : `${e(id)} (${e(name)})`;
    }

    ////////////////////////////////////////////////////////////////////////////////
    //   Modal
    ////////////////////////////////////////////////////////////////////////////////
    /**
     * モーダルを開く
     * @param {Array} workspaces  ワークスペース一覧(ワークスペース一覧APIの結果のdata)
     * @param {function} onFinished  同期処理の登録完了後に呼ばれる
     */
    function open(workspaces, onFinished = null) {
        const esc = (v) => fn.cv(v, '', true);

        // 状態
        const state = {
            step: 1,
            sourceId: null,
            targetType: 'new',     // 同期先の種別: 'existing'(既存) / 'new'(新規作成) / null(未選択)。STEP2は最初から新規作成を選択した状態にする
            targetExistingId: null,  // 既存の同期先のワークスペースID
            newWorkspace: {id: '', name: '', description: ''},   // 新規作成するワークスペース(STEP2の新規行の入力内容)
            menus: null,             // STEP3で取得したメニュー一覧
            menusSelected: null,     // 選択したメニューID配列(STEP3の再表示用)
            // STEP3の設定(ITAのメニューエクスポート設定と同じ項目)
            settings: { mode: '1', time: '', discard: '1', journal: '1' },
        };

        const sorted = workspaces.slice().sort((a, b) => a.name.toLowerCase() < b.name.toLowerCase() ? -1 : 1);
        const wsName = (id) => { const w = workspaces.find((x) => x.id === id); return w ? w.name : ''; };
        const wsLabelById = (id) => wsLabel(id, wsName(id));
        /** 同期先の表示(新規作成の場合は「新規作成」バッジ付き) */
        const targetLabel = () => state.targetType === 'new'
            ? `${wsLabel(state.newWorkspace.id, state.newWorkspace.name)}<span class="wscopyNewBadge">${getText("000-82055", "新規作成")}</span>`
            : wsLabelById(state.targetExistingId);

        const dialog = new Dialog({
            mode: 'modeless',
            position: 'center',
            width: '900px',
            header: { title: getText("000-82051", "ワークスペースの同期") },   // render()で各STEPのタイトルに更新する
            footer: {
                button: {
                    ok: { text: getText("000-82053", "決定"), action: "positive", style: "width:200px;" },
                    back: { text: getText("000-82026", "戻る"), action: "normal" },
                    cancel: { text: getText("000-80013", "キャンセル"), action: "normal" },
                }
            },
        },
        {
            ok: () => onOk(),
            back: () => onBack(),
            cancel: () => dialog.close(),
        });

        const $body = () => $(dialog.$.dbody);
        // エラー表示(ITAと同じ ul.commonErrorList > li.commonErrorItem)。msgは文字列または文字列の配列
        const showError = (msg) => {
            const list = [].concat(msg || []);
            $body().find('.wscopy_error')
                .html(list.map((m) => `<li class="commonErrorItem"><span class="icon icon-circle_exclamation"></span>${esc(m)}</li>`).join(''))
                .css('display', list.length ? '' : 'none');
        };

        // ---------------------------------------------------------------- render
        function render() {
            $(dialog.$.header).find('.dialogHeaderTitle')
                .text(`${getText("000-82051", "ワークスペースの同期")} (${state.step}/3)`);
            // 戻るボタンはSTEP2,3のみ
            $(dialog.$.footer).find('[data-kind="back"]').closest('li').css('display', state.step == 1 ? 'none' : '');

            if (state.step == 1) renderStep1();
            else if (state.step == 2) renderStep2();
            else renderStep3();
            updateOk();
        }

        /** 決定ボタンの活性制御: 何も選択されていない場合は無効にする */
        function updateOk() {
            let enabled;
            if (state.step == 1) {
                enabled = $body().find('input[name="wscopy_source"]:checked').length > 0;
            } else if (state.step == 2) {
                // 既存を選択している、または新規行を選択してIDと名称を入力している
                const $r = $body().find('input[name="wscopy_target"]:checked');
                enabled = $r.length > 0 && (!$r.attr('data-new') ||
                    ($body().find('.wscopy_new_id').val().trim() !== '' && $body().find('.wscopy_new_name').val().trim() !== ''));
            } else {
                enabled = $body().find('.exportImportCheckItem:checked').length > 0 &&
                    !($body().find('.exportMode:checked').val() === '2' && $body().find('.exportModeTime').val().trim() === '');
            }
            $(dialog.$.footer).find('[data-kind="ok"]').prop('disabled', !enabled);
        }

        const errorHtml = '<ul class="commonErrorList wscopy_error" style="display:none;"></ul>';
        const wrapTable = (inner) =>
            `<div class="tableContainer viewTable"><div class="tableBody">` +
            `<table class="table" width="100%">${inner}</table></div></div>`;
        const th = (text, width) =>
            `<th class="tHeadTh th" ${width ? `width="${width}"` : ''}><div class="ci">${text}</div></th>`;
        const td = (inner, cls = 'tBodyTd td') => `<td class="${cls}"><div class="ci">${inner}</div></td>`;
        // 先頭列は tBodyTh を付ける(行の左側の枠線のため。一覧画面と同じ)
        const tdFirst = (inner) => td(inner, 'tBodyTh tBodyTd td');
        // 入力欄を入れるセル(common.css の .tBodyTdInput > .ci で padding: 4px になる)
        const tdInput = (inner) => td(inner, 'tBodyTd td tBodyTdInput');
        // 表内のチェックボックス/ラジオボタン(ITAの fn.html.check / fn.html.radio と同じマークアップ。idは行ごとに一意にする)
        const checkbox = (id, className, value, attrs = '') =>
            `<div class="checkboxWrap"><input type="checkbox" id="${id}" class="checkbox ${className}" value="${esc(value)}" ${attrs}>` +
            `<label for="${id}" class="checkboxLabel"></label></div>`;
        const radio = (id, name, value, attrs = '') =>
            `<div class="radioWrap"><input type="radio" id="${id}" name="${name}" class="radio" value="${esc(value)}" ${attrs}>` +
            `<label for="${id}" class="radioLabel"></label></div>`;

        // ---------------------------------------------------------------- STEP1
        function renderStep1() {
            let rows = '';
            for (const w of sorted) {
                rows += `<tr class="tBodyTr tr wscopy_row" style="cursor:pointer;">` +
                    tdFirst(radio(`wscopySource_${w.id}`, 'wscopy_source', w.id, w.id === state.sourceId ? 'checked' : '')) +
                    td(esc(w.id)) + td(esc(w.name)) + td(esc(w.informations.description)) + `</tr>`;
            }
            const table = wrapTable(
                `<thead class="thead"><tr class="tHeadTr tr">${th(getText("000-82056", "選択"), '60px')}${th(getText("000-82057", "ワークスペースID"), '250px')}${th(getText("000-82058", "ワークスペース名"))}${th(getText("000-82059", "説明"))}</tr></thead>` +
                `<tbody class="tbody">${rows}</tbody>`);
            dialog.setBody(`<div class="wscopyStep"><div class="commonTitle">${STEP_TITLES[1]}</div><p class="wscopyDescription">${getText("000-82060", "同期元のワークスペースを選択してください。")}</p>${errorHtml}${table}</div>`);
        }

        // ---------------------------------------------------------------- STEP2
        // 同期先は1つだけ(ラジオボタン)。表の先頭に「新規作成」行を置き、選択するとID・名称・説明を入力できる。
        function renderStep2() {
            const nw = state.newWorkspace;
            const newRow = `<tr class="tBodyTr tr wscopy_row wscopy_new_row" style="cursor:pointer;">` +
                tdFirst(radio('wscopyTargetNewRow', 'wscopy_target', '', `data-new="1" ${state.targetType === 'new' ? 'checked' : ''}`)) +
                // 新規行であることは、入力欄のプレースホルダーで示す(入力するとプレースホルダーは消えるため、aria-labelにも同じ文言を入れる)
                tdInput(`<input type="text" class="inputText input wscopy_new_id" maxlength="36" placeholder="${getText("000-82062", "新規作成: ワークスペースID")}" aria-label="${getText("000-82062", "新規作成: ワークスペースID")}" value="${esc(nw.id)}">`) +
                tdInput(`<input type="text" class="inputText input wscopy_new_name" maxlength="255" placeholder="${getText("000-82063", "新規作成: ワークスペース名")}" aria-label="${getText("000-82063", "新規作成: ワークスペース名")}" value="${esc(nw.name)}">`) +
                tdInput(`<input type="text" class="inputText input wscopy_new_desc" maxlength="4000" placeholder="${getText("000-82064", "新規作成: 説明")}" aria-label="${getText("000-82064", "新規作成: 説明")}" value="${esc(nw.description)}">`) +
                `</tr>`;

            let rows = '';
            for (const w of sorted) {
                if (w.id === state.sourceId) continue;   // 同期元は表示しない
                rows += `<tr class="tBodyTr tr wscopy_row" style="cursor:pointer;">` +
                    tdFirst(radio(`wscopyTarget_${w.id}`, 'wscopy_target', w.id, state.targetType === 'existing' && state.targetExistingId === w.id ? 'checked' : '')) +
                    td(esc(w.id)) + td(esc(w.name)) + td(esc(w.informations.description)) + `</tr>`;
            }
            const table = wrapTable(
                `<thead class="thead"><tr class="tHeadTr tr">${th(getText("000-82056", "選択"), '60px')}${th(getText("000-82057", "ワークスペースID"), '250px')}${th(getText("000-82058", "ワークスペース名"))}${th(getText("000-82059", "説明"))}</tr></thead>` +
                `<tbody class="tbody">${newRow}${rows}</tbody>`);
            dialog.setBody(
                `<div class="wscopyStep"><div class="commonTitle">${STEP_TITLES[2]}</div>` +
                `<p class="wscopyDescription">${getText("000-82061", "同期先のワークスペースを選択してください。新規に作成する場合は、先頭の「新規作成」行を選択して入力してください。(同期元: {0})", wsLabelById(state.sourceId))}</p>` +
                `${errorHtml}${table}</div>`);

            // 新規行の入力欄にフォーカス/入力したら、新規行を選択状態にする
            $body().find('.wscopy_new_row input[type="text"]').on('focus input', function() {
                const $radio = $body().find('#wscopyTargetNewRow');
                if (!$radio.prop('checked')) $radio.prop('checked', true).trigger('change');
            });
        }

        /** STEP2の選択・入力内容をstateに保存 */
        function saveStep2() {
            const $r = $body().find('input[name="wscopy_target"]:checked');
            state.targetType = $r.length ? ($r.attr('data-new') ? 'new' : 'existing') : null;
            state.targetExistingId = state.targetType === 'existing' ? $r.val() : null;
            const $n = $body().find('.wscopy_new_row');
            state.newWorkspace = {
                id: $n.find('.wscopy_new_id').val().trim(),
                name: $n.find('.wscopy_new_name').val().trim(),
                description: $n.find('.wscopy_new_desc').val(),
            };
        }

        /** 入力チェック。エラーメッセージの配列を返す(エラーなしなら空配列) */
        function validateStep2() {
            if (!state.targetType) {
                return [getText("000-82065", "同期先のワークスペースを選択してください。")];
            }
            if (state.targetType !== 'new') {
                return [];
            }
            const errors = [], r = state.newWorkspace;
            if (r.id == '') {
                errors.push(getText("000-82066", "ワークスペースIDを入力してください。"));
            } else if (!WS_ID_PATTERN.test(r.id)) {
                errors.push(getText("000-82067", "ワークスペースIDは、半角英数字・ハイフン・アンダースコアの36文字以内で入力してください。({0})", r.id));
            } else if (workspaces.some((w) => w.id === r.id)) {
                errors.push(getText("000-82068", "ワークスペースID「{0}」は既に使用されています。", r.id));
            }
            if (r.name == '') {
                errors.push(getText("000-82069", "ワークスペース名を入力してください。"));
            }
            return errors;
        }

        // ---------------------------------------------------------------- STEP3
        // ITAのメニューエクスポート画面(export_import.js / export_import.css)と同じ構成・クラス名:
        //   左: 設定欄(同期元/同期先) 右: メニュー選択(全てのメニュー > メニューグループ > メニュー)
        // メニュー階層はITAと同様に、メニューグループ(group)の下にメニュー(menus)を持つ。
        // (ITAのようなサブメニューグループ(parent_id)はダミーデータでは未使用)

        /** ITAの fn.html.checkboxText 相当(プラットフォーム側の common.js は引数が異なるため自前で生成) */
        const checkboxText = (className, value, id, attrs, text) =>
            `<div class="checkboxTextWrap"><input type="checkbox" class="checkboxText ${className}" value="${esc(value)}" id="${id}" ${attrs}>` +
            `<label for="${id}" class="checkboxTextLabel"><span class="checkboxTextMark"></span><span class="checkboxTextText">${text}</span></label></div>`;

        /** disp_seq → 名前の順で並べ替え(ITA export_import.js の dispSeqSort 相当) */
        function dispSeqSort(data) {
            data.sort((a, b) => {
                if (a.disp_seq !== b.disp_seq) return a.disp_seq < b.disp_seq ? -1 : 1;
                const aa = a.menu_group_name || a.menu_name || '', bb = b.menu_group_name || b.menu_name || '';
                return aa < bb ? -1 : aa > bb ? 1 : 0;
            });
        }

        /** 階層データの作成(ITA export_import.js の createMenuGroupList 相当): 子グループを親グループの menus に入れる */
        function createMenuGroupList(list) {
            const groups = $.extend(true, [], list);
            const top = [], childs = [], unknownParents = [];
            for (const g of groups) {
                g.menus = g.menus || [];
                if (g.parent_id === null || g.parent_id === undefined) {
                    top.push(g);
                } else {
                    childs.push(g);
                    // 親が一覧に存在しない場合は、不明な親を追加する
                    if (!groups.some((x) => x.id === g.parent_id) && !unknownParents.includes(g.parent_id)) unknownParents.push(g.parent_id);
                }
            }
            for (const id of unknownParents) {
                top.push({disp_seq: -1, id: id, menu_group_name: getText("000-82085", "(不明なメニューグループ)"), menus: [], parent_id: null, unknown: true});
            }
            for (const parent of top) {
                for (const child of childs) {
                    if (parent.id === child.parent_id) {
                        dispSeqSort(child.menus);
                        parent.menus.push(child);
                    }
                }
                dispSeqSort(parent.menus);
            }
            dispSeqSort(top);
            return top;
        }

        /** メニューグループ/メニューのHTML(ITA export_import.js の menuGroupHtml 相当) */
        function menuGroupHtml(menuGroupList) {
            let html = '<ul class="exportImportList">' +
                '<li class="exportImportItem exportImportAllMenu">' +
                    '<div class="exportImportName exportImportAllMenuName">' +
                        checkboxText('exportImportCheck exportImportCheckAll', 'selectAll', 'selectAll', 'checked', getText("000-82083", "全てのメニュー")) +
                    '</div>' +
                    '<ul class="exportImportList exportImportAllMenuList">';

            const menuGroup = (item, className) => {
                const openFlag = !!item.unknown,
                      unknownClass = item.unknown ? ' exportImportMenuGroupNameUnkown' : '';
                html += `<li class="exportImportItem ${className}">` +
                    `<div class="exportImportName ${className}Name${unknownClass}">` +
                        checkboxText('exportImportCheck exportImportCheckList', item.id, `menuGroup${item.id}`, 'checked', esc(item.menu_group_name)) +
                        '<div class="exportImportToggleWrap">' +
                            '<button type="button" class="menuGroupToggle iconButton button"><span class="inner">' +
                            `<span class="icon icon-${openFlag ? 'minus' : 'plus'} iconButtonIcon"></span><span class="iconButtonBody">${getText("000-82084", "詳細")}</span></span></button>` +
                        '</div>' +
                    '</div>' +
                    `<ul class="exportImportList ${className}List" style="display:${openFlag ? 'block' : 'none'}">`;
                menuList(item.menus, item.id);
                html += '</ul></li>';
            };
            const menuList = (list, menuGroupId) => {
                for (const item of list) {
                    if (!item.parent_id) {
                        // メニュー。選択値はITAのエクスポートと同じ menu_name_rest
                        html += '<li class="exportImportItem exportImportMenu"><div class="exportImportName exportImportMenuName">' +
                            checkboxText('exportImportCheck exportImportCheckItem', item.menu_name_rest, `menuItem${item.id}`,
                                `checked data-menu-group="${esc(menuGroupId)}"`, esc(item.menu_name)) +
                            '</div></li>';
                    } else {
                        menuGroup(item, 'exportImportSubMenuGroup');
                    }
                }
            };
            for (const item of menuGroupList) {
                menuGroup(item, 'exportImportMenuGroup');
            }
            return html + '</ul></li></ul>';
        }

        /** 画面最上部の「同期元 → 同期先」表示 */
        function copyFlowHtml() {
            const box = (title, value) =>
                `<div class="wscopyCopyBox"><div class="wscopyCopyBoxTitle">${title}</div><div class="wscopyCopyBoxName">${value}</div></div>`;
            return '<div class="wscopyCopyFlow">' +
                box(getText("000-82072", "同期元ワークスペース"), wsLabelById(state.sourceId)) +
                '<div class="wscopyCopyArrow"><span class="icon icon-arrow01_right"></span></div>' +
                box(getText("000-82073", "同期先ワークスペース"), targetLabel()) +
                '</div>';
        }

        /** 左の設定欄(モード/廃止情報/履歴) */
        function settingHtml() {
            return '<div class="exportImportSetting">' +
                '<div class="commonTitle">' + getText("000-82074", "同期設定") + '</div>' +
                settingOptionsHtml() +
                '</div>';
        }

        /** ITAの fn.html.radioText 相当(プラットフォーム側の common.js には無いため自前で生成) */
        const radioText = (className, value, id, checked, text) =>
            `<div class="radioTextWrap defaultRadioTextWrap"><input type="radio" class="radioText ${className}" name="${className}" value="${value}" id="${id}" ${checked ? 'checked' : ''}>` +
            `<label for="${id}" class="radioTextLabel"><span class="radioTextMark"></span><span class="radioTextText">${text}</span></label></div>`;

        /** モード / 廃止情報 / 履歴(ITA export_import.js の exportSettingHtml 相当) */
        function settingOptionsHtml() {
            const st = state.settings;
            return '<div class="commonSubTitle">' + getText("000-82034", "モード") + '</div>' +
                '<div class="commonBody commonWrap">' +
                    radioText('exportMode', '1', 'exportModeEnvironment', st.mode == '1', getText("000-82076", "環境移行")) +
                    radioText('exportMode', '2', 'exportModeTime', st.mode == '2', getText("000-82077", "時刻指定")) +
                    fn.html.dateInput('hm', 'exportModeTime', esc(st.time), 'exportModeTime', st.mode == '2' ? {} : {disabled: 'disabled'}) +
                '</div>' +
                '<div class="commonSubTitle">' + getText("000-82035", "廃止情報") + '</div>' +
                '<div class="commonBody commonWrap">' +
                    radioText('exportDiscard', '1', 'exportDiscardInclude', st.discard == '1', getText("000-82078", "廃止を含む")) +
                    radioText('exportDiscard', '2', 'exportDiscardNot', st.discard == '2', getText("000-82079", "廃止を除く")) +
                '</div>' +
                '<div class="commonSubTitle">' + getText("000-82080", "履歴") + '</div>' +
                '<div class="commonBody commonWrap">' +
                    radioText('exportJournal', '1', 'exportJournalInclude', st.journal == '1', getText("000-82081", "履歴あり")) +
                    radioText('exportJournal', '2', 'exportJournalNot', st.journal == '2', getText("000-82082", "履歴なし")) +
                '</div>';
        }

        /** 設定欄の入力内容をstateに保存 */
        function saveSettings() {
            const $s = $body().find('.exportImportSetting');
            if (!$s.length) return;
            state.settings = {
                mode: $s.find('.exportMode:checked').val(),
                time: $s.find('.exportModeTime').val(),
                discard: $s.find('.exportDiscard:checked').val(),
                journal: $s.find('.exportJournal:checked').val(),
            };
        }

        /** ITAのエクスポートAPIは「YYYY/MM/DD hh:mm」の形式のみ受け付ける。入力値(「-」区切り・秒付きも可)をこの形式にそろえる */
        const normalizeTime = (t) => t.trim().replace(/-/g, '/').replace(/^(\S+ \d{2}:\d{2}):\d{2}$/, '$1');

        /** 時刻指定の入力チェック(モードが時刻指定のときのみ) */
        const TIME_PATTERN = /^\d{4}[-\/]\d{2}[-\/]\d{2} \d{2}:\d{2}(:\d{2})?$/;
        function settingsError() {
            saveSettings();
            if (state.settings.mode == '2' && !TIME_PATTERN.test(state.settings.time)) {
                return getText("000-82070", "時刻指定の日時を「yyyy-MM-dd HH:mm」の形式で入力してください。");
            }
            return '';
        }

        /** 設定欄のイベント(時刻指定の活性制御、カレンダー) */
        function settingEvents() {
            const $time = $body().find('.exportModeTime'),
                  $calendar = $body().find('.inputDateCalendarButton');
            $time.attr('placeholder', 'yyyy-MM-dd HH:mm');
            $calendar.attr('data-timeflag', 'hm').prop('disabled', state.settings.mode != '2');
            fn.setDatePickerEvent($time, getText("000-82077", "時刻指定"));
            $body().find('.exportMode').on('change', function() {
                const timeMode = $(this).val() === '2';
                $time.prop('disabled', !timeMode);
                $calendar.prop('disabled', !timeMode);
            });
        }

        /** ITA export_import.js の commonEvents 相当: 親子のチェック連動と詳細ボタン */
        function menuEvents() {
            const parentCheck = function($check) {
                if ($check.is('.exportImportCheckAll')) return;
                const $checks = $check.closest('.exportImportList').children('.exportImportItem').children('.exportImportName').find('.exportImportCheck');
                let checkNum = 0, oneOrMoreNum = 0;
                $checks.each(function() {
                    if ($(this).prop('checked')) checkNum++;
                    if ($(this).closest('.checkboxTextWrap').is('.checkboxTextOneOrMore')) oneOrMoreNum++;
                });
                const $parentCheckWrap = $check.closest('.exportImportList').prev('.exportImportName').find('.checkboxTextWrap'),
                      $parentCheck = $parentCheckWrap.find('.exportImportCheck');
                $parentCheckWrap.removeClass('checkboxTextOneOrMore');
                if ($parentCheck.length) {
                    if ($checks.length === checkNum && oneOrMoreNum === 0) {
                        $parentCheck.prop('checked', true);
                    } else if (checkNum > 0) {
                        $parentCheck.prop('checked', true);
                        $parentCheckWrap.addClass('checkboxTextOneOrMore');
                    } else {
                        $parentCheck.prop('checked', false);
                    }
                    parentCheck($parentCheck);
                }
            };
            $body().find('.exportImportCheck').on('change', function() {
                const $check = $(this);
                parentCheck($check);
                // 子要素のチェックを全て変更する
                if ($check.is('.exportImportCheckList, .exportImportCheckAll')) {
                    const $wrap = $check.closest('.checkboxTextWrap'),
                          $children = $check.closest('.exportImportName').next('.exportImportList');
                    $wrap.add($children.find('.checkboxTextOneOrMore')).removeClass('checkboxTextOneOrMore');
                    $children.find('.exportImportCheck').prop('checked', $check.prop('checked'));
                }
                updateOk();
            });
            $body().find('.menuGroupToggle').on('click', function() {
                const $icon = $(this).find('.iconButtonIcon'),
                      $list = $(this).closest('.exportImportName').next('.exportImportList');
                if ($list.is(':visible')) {
                    $list.slideUp(200);
                    $icon.removeClass('icon-minus').addClass('icon-plus');
                } else {
                    $list.slideDown(200);
                    $icon.removeClass('icon-plus').addClass('icon-minus');
                }
            });
        }

        function renderStep3() {
            dialog.setBody('<div class="exportImportContainer wscopyContainer wscopyLoading">' + copyFlowHtml() + '<div class="exportImportBody">' +
                settingHtml() +
                '<div class="exportImportSelect"><div class="commonTitle">' + getText("000-82075", "同期メニュー選択") + '</div>' +
                    `${errorHtml}<div class="wscopy_menus nowLoading" role="status" aria-label="${getText("000-82086", "読み込み中...")}"></div></div>` +
                '</div></div>');

            settingEvents();

            const show = (menus) => {
                state.menus = menus;
                $body().find('.wscopyContainer').removeClass('wscopyLoading');   // 読み込み中は進捗バーだけを表示していた
                $body().find('.wscopy_menus').removeClass('nowLoading').html(menuGroupHtml(createMenuGroupList(menus)));
                // 戻ってきた場合は前回の選択を復元(未選択の初期状態は全選択)
                if (state.menusSelected !== null) {
                    $body().find('.exportImportCheck').prop('checked', false);
                    $body().find('.exportImportCheckItem').each(function() {
                        $(this).prop('checked', state.menusSelected.includes($(this).val()));
                    });
                }
                menuEvents();
                if (state.menusSelected !== null) {
                    // 親(グループ/全て)の状態を子から再計算
                    $body().find('.exportImportCheckItem').each(function() { $(this).trigger('change'); });
                }
                updateOk();
            };

            // メニュー一覧は同期元ごとに取得(戻って同じ同期元なら再利用)
            if (state.menus !== null) {
                show(state.menus);
            } else {
                get_menus(state.sourceId).then(show).catch(() => {
                    // 取得に失敗した場合(権限がない場合など)。詳細は call_api_promise が表示する
                    $body().find('.wscopyContainer').removeClass('wscopyLoading');
                    $body().find('.wscopy_menus').removeClass('nowLoading').text(getText("000-82087", "メニュー一覧を取得できませんでした。"));
                });
            }
        }

        // ---------------------------------------------------------------- buttons
        function onOk() {
            if (state.step == 1) {
                const selected = $body().find('input[name="wscopy_source"]:checked').val();
                if (!selected) {
                    showError(getText("000-82060", "同期元のワークスペースを選択してください。"));
                    return;
                }
                if (selected !== state.sourceId) {
                    // 同期元が変わったら以降の選択をリセット
                    state.sourceId = selected;
                    state.targetType = 'new';   // 同期元が変わった場合も、STEP2は新規作成を選択した状態に戻す
                    state.targetExistingId = null;
                    state.newWorkspace = {id: '', name: '', description: ''};
                    state.menus = null;
                    state.menusSelected = null;
                }
                state.step = 2;
                render();
            } else if (state.step == 2) {
                saveStep2();
                const err = validateStep2();
                if (err.length) {
                    showError(err);
                    return;
                }
                // 新規ワークスペースはこの時点では作成しない
                state.step = 3;
                render();
            } else {
                const selectedMenus = $body().find('.exportImportCheckItem:checked').map((i, e) => $(e).val()).get();
                if (selectedMenus.length == 0) {
                    showError(getText("000-82071", "同期するメニューを1つ以上選択してください。"));
                    return;
                }
                const settingErr = settingsError();
                if (settingErr) {
                    showError(settingErr);
                    return;
                }
                state.menusSelected = selectedMenus;
                confirmExecute(selectedMenus);
            }
        }

        /** 実行前の確認(OKで新規ワークスペースの作成と同期処理の登録を開始。キャンセルならSTEP3のまま) */
        function confirmExecute(selectedMenus) {
            // 同期元 → 同期先の表示はSTEP3の最上部と同じ(copyFlowHtml)
            let html = '<div class="wscopyConfirm">' +
                `<p class="wscopyConfirmText">${getText("000-82088", "同期元のワークスペースから、同期先のワークスペースへ、選択したメニュー({0}件)を同期します。\n同期はバックグラウンドで実行されます。実行してよろしいですか？", `<b>${selectedMenus.length}</b>`).replace(/\n/g, '<br>')}</p>` +
                copyFlowHtml();
            if (state.targetType === 'new') {
                html += `<p class="wscopyConfirmText">${getText("000-82089", "同期先は新規にワークスペースを作成します。作成が完了してから同期を開始します。")}</p>`;
            }
            html += '</div>';

            confirmMessage(getText("000-80017", "実行確認"), html, () => execute(selectedMenus), null,
                { okText: getText("000-82054", "同期実行"), okStyle: 'width:200px;' });
        }

        function onBack() {
            if (state.step == 3) {
                saveSettings();
                state.menusSelected = $body().find('.exportImportCheckItem:checked').map((i, e) => $(e).val()).get();
                state.step = 2;
            } else if (state.step == 2) {
                saveStep2();
                state.step = 1;
            } else {
                return;
            }
            render();
        }

        /** 新規ワークスペースの作成 → 同期処理の登録 → モーダルを閉じる */
        function execute(selectedMenus) {
            dialog.buttonDisabled();
            $(dialog.$.header).find('.dialogHeaderTitle').text(getText("000-82051", "ワークスペースの同期"));
            // 実行中の表示: 文言(大きめ)の下に進捗バー(common.css の .nowLoading)
            const progress = (msg) => $body().html(`<div class="wscopyProgress"><div class="wscopyProgressText">${msg}</div><div class="wscopyProgressBar nowLoading"></div></div>`);

            // ワークスペース作成中・同期登録中にページを離れようとしたら、ブラウザの確認ダイアログを出す
            // (確認の文言はブラウザ固定で、変更できない)
            const onBeforeUnload = (e) => {
                e.preventDefault();
                e.returnValue = '';
            };
            window.addEventListener('beforeunload', onBeforeUnload);

            (async () => {
                try {
                    // 新規ワークスペースの作成(完了まで待機)
                    const nw = state.newWorkspace;
                    if (state.targetType === 'new') {
                        progress(`${getText("000-82090", "ワークスペースを作成しています...")}<br>${wsLabel(nw.id, nw.name)}`);
                        await create_workspace({id: nw.id, name: nw.name, informations: {description: nw.description, environments: [], workspace_administrators: []}});
                        // 作成者に付与されたワークスペース管理者ロールをトークンに反映する(古いトークンのままだと、同期先の権限チェックで401になる)
                        await CommonAuth.refreshTokenForce();
                    }
                    // 同期処理の登録(実処理はバックエンドで進むため待たない)
                    progress(getText("000-82091", "同期処理を登録しています..."));
                    await request_copy({
                        from_workspace_id: state.sourceId,
                        to_workspace_id: state.targetType === 'new' ? nw.id : state.targetExistingId,
                        menu: selectedMenus,                                         // ITAのエクスポートと同じ menu_name_rest の配列
                        mode: state.settings.mode,                                   // 1:環境移行 2:時刻指定
                        ...(state.settings.mode == '2' ? {specified_timestamp: normalizeTime(state.settings.time)} : {}),   // モード2のみ必須
                        abolished_type: state.settings.discard,                      // 1:廃止を含む 2:廃止を除く
                        journal_type: state.settings.journal,                        // 1:履歴あり 2:履歴なし
                    });
                    await dialog.close();
                    alertMessage(getText("000-80018", "処理結果"), getText("000-82092", "同期処理を登録しました。同期はバックグラウンドで実行されます。"));
                    if (onFinished !== null) onFinished();
                } catch (e) {
                    console.log(e);
                    await dialog.close();
                    alertMessage(getText("000-80018", "処理結果"), getText("000-82093", "同期処理の登録に失敗しました。"));
                } finally {
                    window.removeEventListener('beforeunload', onBeforeUnload);
                }
            })();
        }

        dialog.open('');

        // 行クリックで選択/解除(行内のラジオ・チェックボックスを操作する)
        $body().on('click', '.wscopy_row, .exportImportName', function(e) {
            if ($(e.target).closest('input, label, button, a').length) return;   // 直接操作は各要素に任せる
            // 入れ子の行(メニュー)のクリックが親の行(グループ)に伝わらないようにする
            e.stopPropagation();
            $(this).find('input[name="wscopy_source"], input[name="wscopy_target"], .exportImportCheck').first().trigger('click');
        });
        $body().on('change input', 'input', updateOk);

        render();
    }

    return { open: open, getHistory: get_history, getJournal: get_journal, label: wsLabel, isInProgress: isInProgress };
})();

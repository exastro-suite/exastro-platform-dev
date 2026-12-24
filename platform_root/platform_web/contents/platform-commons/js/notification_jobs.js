/*
#   Copyright 2026 NEC Corporation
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
    const workspace_id = window.location.pathname.split("/")[4];

    const paging = {
        display_page_no: 1,
        move_to_page_no: 1,
        rows_per_page: DEFAULT_ROWS_PER_PAGE,
        total: 0,
    }

    const sort = {
        key: "create_timestamp",
        order: "desc",
    }

    const filter = {
        id: "",
        notification_status: "",
        destination_kind: "",
        destination_name: "",
        http_response_code: "",
        retry_count: "",
        from_date: "",
        to_date: "",
        notification_from_date: "",
        notification_to_date: "",
    }

    // 詳細画面から「一覧へ戻る」で戻ってきたときに、直前の検索条件を復元するためのキー
    const SEARCH_STATE_STORAGE_KEY = 'notification_jobs_search_state_' + workspace_id;

    //
    // 検索条件・ソート・表示ページを画面入力欄へ反映する
    //
    function apply_search_state_to_inputs() {
        $('#filter_id').val(filter.id);
        $('#filter_status').val(filter.notification_status);
        $('#filter_destination_kind').val(filter.destination_kind);
        $('#filter_destination_name').val(filter.destination_name);
        $('#filter_http_response_code').val(filter.http_response_code);
        $('#filter_retry_count').val(filter.retry_count);
        $('#filter_from_date').val(filter.from_date.replaceAll('-', '/'));
        $('#filter_to_date').val(filter.to_date.replaceAll('-', '/'));
        $('#filter_notification_from_date').val(filter.notification_from_date.replaceAll('-', '/'));
        $('#filter_notification_to_date').val(filter.notification_to_date.replaceAll('-', '/'));
    }

    //
    // sessionStorageに保存されている直前の検索条件・ソート・表示ページを復元する
    //
    function restore_search_state() {
        const saved = fn.storage.get(SEARCH_STATE_STORAGE_KEY, 'session');
        if (!saved) return;

        Object.assign(filter, saved.filter);
        Object.assign(sort, saved.sort);
        paging.move_to_page_no = saved.current_page || 1;

        apply_search_state_to_inputs();
    }

    //
    // 現在の検索条件・ソート・表示ページをsessionStorageへ保存する(一覧へ戻った際の復元用)
    //
    function save_search_state() {
        fn.storage.set(SEARCH_STATE_STORAGE_KEY, {
            filter: filter,
            sort: sort,
            current_page: paging.display_page_no,
        }, 'session');
    }

    CommonAuth.onAuthSuccess(() => {
        new CommonUi(`#container`);
        maintenanceMode();
        load_main();
    });

    function load_main() {
        restore_search_state();

        Promise.all([
            // Load Common Contents
            loadCommonContents(),
            // get notification job list (latest DEFAULT_ROWS_PER_PAGE records)
            call_api_promise_notification_jobs(),
        ]).then(function(results) {
            // Display Menu
            displayMenu('menu_notification_jobs');
            // Display Topic Path
            displayTopicPath([
                {"text": getText("000-94003", "通知ジョブ対象ワークスペース一覧"), "href": location_conf.href.workspaces.notification_jobs.workspaces.replace(/{organization_id}/g, CommonAuth.getRealm())},
                {"text": getText("000-94002", "通知ジョブ一覧"), "href": location_conf.href.workspaces.notification_jobs.list.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id)},
            ]);

            display_notification_jobs_list(results[1].data);
            update_sort_icons();
            finish_onload_progress();
            disable_event_elements(false);
        }).catch((e) => {
            console.log('[ERROR] load_main catch');
            finish_onload_progress_at_error();
            if(typeof e != "undefined") console.log(e);
            return;
        });
    }

    //
    // get notification job list api call
    //
    function call_api_promise_notification_jobs(current_page = paging.move_to_page_no, page_size = paging.rows_per_page) {
        const data = {
            "page_size": page_size,
            "current_page": current_page,
            "sort_key": sort.key,
            "sort_order": sort.order,
        };
        if(filter.id !== "") data["id"] = filter.id;
        if(filter.notification_status !== "") data["notification_status"] = filter.notification_status;
        if(filter.destination_kind !== "") data["destination_kind"] = filter.destination_kind;
        if(filter.destination_name !== "") data["destination_name"] = filter.destination_name;
        if(filter.http_response_code !== "") data["http_response_code"] = filter.http_response_code;
        if(filter.retry_count !== "") data["retry_count"] = filter.retry_count;
        if(filter.from_date !== "") data["from_date"] = filter.from_date;
        if(filter.to_date !== "") data["to_date"] = filter.to_date;
        if(filter.notification_from_date !== "") data["notification_from_date"] = filter.notification_from_date;
        if(filter.notification_to_date !== "") data["notification_to_date"] = filter.notification_to_date;

        return call_api_promise({
            type: "GET",
            url: api_conf.api.workspaces.notification_jobs.get.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id),
            headers: {
                Authorization: "Bearer " + CommonAuth.getToken(),
            },
            data: data,
        });
    }

    //
    // 通知ステータスの表示用ラベル(色分け)
    //
    function notification_status_label(status) {
        const colors = {
            "Unsent": "#757575",
            "Successful": "#2e7d32",
            "Failed": "#c62828",
            "AbortedExpired": "#ef6c00",
        };
        const color = colors[status] || "#333333";
        return `<span style="color:${color}; font-weight:bold;">${fn.cv(status,'',true)}</span>`;
    }

    //
    // 通知ジョブ一覧表示
    //
    function display_notification_jobs_list(result) {
        paging.display_page_no = paging.move_to_page_no;
        paging.total = result.total;
        save_search_state();

        $('#notification_jobs_list .datarow').remove();

        const jobs = result.data;
        if (jobs.length == 0) {
            $('#notification_jobs_list .notfound').css('display','');
        } else {
            $('#notification_jobs_list .notfound').css('display','none');
            const row_template = $('#notification_jobs_list .datarow-template').clone(true).removeClass('datarow-template').addClass('datarow').prop('outerHTML');

            let html = '';
            for(const job of jobs) {
                html += row_template
                    .replace(/\$\{notification_id\}/g, fn.cv(job.id,'',true))
                    .replace(/\$\{destination_name\}/g, fn.cv(job.destination_name,'',true))
                    .replace(/\$\{destination_kind\}/g, fn.cv(job.destination_kind,'',true))
                    .replace(/\$\{notification_status_label\}/g, notification_status_label(job.notification_status))
                    .replace(/\$\{create_timestamp\}/g, fn.date(new Date(job.create_timestamp),'yyyy/MM/dd HH:mm:ss'))
                    .replace(/\$\{notification_timestamp\}/g, job.notification_timestamp ? fn.date(new Date(job.notification_timestamp),'yyyy/MM/dd HH:mm:ss') : '-')
                    .replace(/\$\{http_response_code\}/g, fn.cv(job.http_response_code,'-',true))
                    .replace(/\$\{servicenow_method\}/g, fn.cv(job.servicenow_method,'-',true))
                    .replace(/\$\{retry_count\}/g, fn.cv(job.retry_count,'-',true));
            }
            $('#notification_jobs_list tbody').append(html);
            $('#notification_jobs_list .datarow').css('display','');

            $('#notification_jobs_list .to_detail, #notification_jobs_list .button_detail').on('click', function() {
                const notification_id = $(this).attr('data-id');
                window.location = location_conf.href.workspaces.notification_jobs.detail.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id).replace(/{notification_id}/g, notification_id);
            });
        }

        $('#notification_jobs_pager .pagingCurrentPage').text(paging.display_page_no);
    }

    //
    // ページ遷移
    //
    function movePage() {
        show_progress();
        disable_event_elements(true);
        call_api_promise_notification_jobs().then((result) => {
            display_notification_jobs_list(result.data);
            disable_event_elements(false);
            hide_progress();
        }).catch(() => {
            disable_event_elements(false);
            hide_progress();
        });
    }

    function disable_event_elements(disabled) {
        $('#btn_search').prop('disabled', disabled);
        $('#btn_clear').prop('disabled', disabled);
        $('#btn_csv_output').prop('disabled', disabled);
        if (disabled) {
            $('#notification_jobs_pager .pagingMoveButton').prop('disabled', true);
        } else {
            const has_prev = paging.display_page_no > 1;
            const has_next = (paging.display_page_no * paging.rows_per_page) < paging.total;
            $('#notification_jobs_pager .pagingMoveButton[data-type=first]').prop('disabled', !has_prev);
            $('#notification_jobs_pager .pagingMoveButton[data-type=prev]').prop('disabled', !has_prev);
            $('#notification_jobs_pager .pagingMoveButton[data-type=next]').prop('disabled', !has_next);
        }
    }

    // search button
    $('#btn_search').on('click', function() {
        filter.id = $('#filter_id').val();
        filter.notification_status = $('#filter_status').val();
        filter.destination_kind = $('#filter_destination_kind').val();
        filter.destination_name = $('#filter_destination_name').val();
        filter.http_response_code = $('#filter_http_response_code').val();
        filter.retry_count = $('#filter_retry_count').val();
        filter.from_date = $('#filter_from_date').val().replaceAll('/', '-');
        filter.to_date = $('#filter_to_date').val().replaceAll('/', '-');
        filter.notification_from_date = $('#filter_notification_from_date').val().replaceAll('/', '-');
        filter.notification_to_date = $('#filter_notification_to_date').val().replaceAll('/', '-');
        paging.move_to_page_no = 1;
        movePage();
    });

    // clear button
    $('#btn_clear').on('click', function() {
        $('#filter_id').val('');
        $('#filter_status').val('');
        $('#filter_destination_kind').val('');
        $('#filter_destination_name').val('');
        $('#filter_http_response_code').val('');
        $('#filter_retry_count').val('');
        $('#filter_from_date').val('');
        $('#filter_to_date').val('');
        $('#filter_notification_from_date').val('');
        $('#filter_notification_to_date').val('');
        filter.id = "";
        filter.notification_status = "";
        filter.destination_kind = "";
        filter.destination_name = "";
        filter.http_response_code = "";
        filter.retry_count = "";
        filter.from_date = "";
        filter.to_date = "";
        filter.notification_from_date = "";
        filter.notification_to_date = "";
        paging.move_to_page_no = 1;
        movePage();
    });

    //
    // ソート見出しのアイコン表示を現在のソート状態に合わせて更新する
    //
    function update_sort_icons() {
        $('#notification_jobs_list thead th.sortableTh').each(function() {
            const $th = $(this);
            const $icon = $th.find('.sortIcon');
            $icon.removeClass('icon-sort icon-sort_asc icon-sort_desc');
            if ($th.attr('data-sort-key') === sort.key) {
                $icon.addClass(sort.order === 'asc' ? 'icon-sort_asc' : 'icon-sort_desc');
            } else {
                $icon.addClass('icon-sort');
            }
        });
    }

    // ソート見出しクリック(同じ項目なら昇順/降順を切り替え、別の項目なら昇順から開始)
    $('#notification_jobs_list thead th.sortableTh').on('click', function() {
        const sort_key = $(this).attr('data-sort-key');
        if (sort.key === sort_key) {
            sort.order = (sort.order === 'asc') ? 'desc' : 'asc';
        } else {
            sort.key = sort_key;
            sort.order = 'asc';
        }
        update_sort_icons();
        paging.move_to_page_no = 1;
        movePage();
    });

    //
    // CSVのフィールド1つをエスケープする
    //
    function csv_field(value) {
        let text = fn.cv(value,'',false).toString();
        // CSVインジェクション対策: Excel等で数式と解釈され得る文字で始まる場合、先頭に ' を付与して文字列として扱わせる
        if (/^[=+\-@\t\r]/.test(text)) {
            text = "'" + text;
        }
        if (/[",\n]/.test(text)) {
            return '"' + text.replaceAll('"', '""') + '"';
        }
        return text;
    }

    //
    // 現在の検索条件に一致する全件を、ページ送りしながら取得する(CSV出力用)
    //
    function fetch_all_notification_jobs_for_export() {
        const export_page_size = 100;
        let all_jobs = [];

        function fetch_next_page(current_page) {
            return call_api_promise_notification_jobs(current_page, export_page_size).then((result) => {
                all_jobs = all_jobs.concat(result.data.data);
                if (result.data.data.length > 0 && all_jobs.length < result.data.total) {
                    return fetch_next_page(current_page + 1);
                }
                return all_jobs;
            });
        }

        return fetch_next_page(1);
    }

    // CSV出力ボタン(検索条件に一致する全件をページ送りで取得し、APIレスポンスの全項目でCSVにする簡易実装)
    $('#btn_csv_output').on('click', function() {
        disable_event_elements(true);
        show_progress();

        fetch_all_notification_jobs_for_export().then((jobs) => {
            output_notification_jobs_csv(jobs);
            disable_event_elements(false);
            hide_progress();
        }).catch(() => {
            disable_event_elements(false);
            hide_progress();
        });
    });

    function output_notification_jobs_csv(jobs) {
        const headers = [
            getText("000-94025", "通知ID"),
            getText("000-94009", "宛先ID"),
            getText("000-94010", "宛先名"),
            getText("000-94011", "通知方式"),
            getText("000-94012", "Func ID"),
            getText("000-94008", "ステータス"),
            getText("000-94013", "送信日時"),
            getText("000-94037", "ServiceNow送信方式"),
            getText("000-94027", "Func情報"),
            getText("000-94028", "通知メッセージ内容"),
            getText("000-94014", "HTTPレスポンスコード"),
            getText("000-94026", "HTTPレスポンスボディ"),
            getText("000-94030", "リトライ有効"),
            getText("000-94031", "リトライ回数"),
            getText("000-94032", "リトライ上限"),
            getText("000-94016", "登録日時"),
            getText("000-94029", "更新日時"),
        ];

        const lines = [headers.map(csv_field).join(',')];
        for(const job of jobs) {
            lines.push([
                csv_field(job.id),
                csv_field(job.destination_id),
                csv_field(job.destination_name),
                csv_field(job.destination_kind),
                csv_field(job.func_id),
                csv_field(job.notification_status),
                csv_field(job.notification_timestamp ? fn.date(new Date(job.notification_timestamp),'yyyy/MM/dd HH:mm:ss') : ''),
                csv_field(job.servicenow_method),
                csv_field(job.func_informations ? JSON.stringify(job.func_informations) : ''),
                csv_field(job.message_informations ? JSON.stringify(job.message_informations) : ''),
                csv_field(job.http_response_code),
                csv_field(job.http_response_body),
                csv_field(job.enable_retry),
                csv_field(job.retry_count),
                csv_field(job.retry_count_limit),
                csv_field(job.create_timestamp ? fn.date(new Date(job.create_timestamp),'yyyy/MM/dd HH:mm:ss') : ''),
                csv_field(job.last_update_timestamp ? fn.date(new Date(job.last_update_timestamp),'yyyy/MM/dd HH:mm:ss') : ''),
            ].join(','));
        }

        fn.download('csv', lines.join('\r\n'), 'notification_jobs_' + fn.date(new Date(),'yyyyMMddHHmmss'));
    }

    // target date picker button (登録日時 = create_timestamp)
    $('#btn_target_date').on('click', function() {
        const date = { from: $('#filter_from_date').val(), to: $('#filter_to_date').val() };
        fn.datePickerDialog('fromTo', true, getText("000-94016", "登録日時"), date).then(function(result) {
            if (result !== 'cancel') {
                $('#filter_from_date').val(result.from);
                $('#filter_to_date').val(result.to);
            }
        });
    });

    // target date picker button (送信日時 = notification_timestamp)
    $('#btn_target_notification_date').on('click', function() {
        const date = { from: $('#filter_notification_from_date').val(), to: $('#filter_notification_to_date').val() };
        fn.datePickerDialog('fromTo', true, getText("000-94013", "送信日時"), date).then(function(result) {
            if (result !== 'cancel') {
                $('#filter_notification_from_date').val(result.from);
                $('#filter_notification_to_date').val(result.to);
            }
        });
    });

    // paging buttons
    $('#notification_jobs_pager .pagingMoveButton[data-type=first]').on('click', function() {
        paging.move_to_page_no = 1;
        movePage();
    });
    $('#notification_jobs_pager .pagingMoveButton[data-type=prev]').on('click', function() {
        paging.move_to_page_no = paging.display_page_no - 1;
        movePage();
    });
    $('#notification_jobs_pager .pagingMoveButton[data-type=next]').on('click', function() {
        paging.move_to_page_no = paging.display_page_no + 1;
        movePage();
    });
});

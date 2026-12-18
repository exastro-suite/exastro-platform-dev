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
    const notification_id = window.location.pathname.split("/")[6];

    CommonAuth.onAuthSuccess(() => {
        new CommonUi(`#container`);
        maintenanceMode();
        load_main();
    });

    function load_main() {
        Promise.all([
            // Load Common Contents
            loadCommonContents(),
            // get notification job detail
            call_api_promise({
                type: "GET",
                url: api_conf.api.workspaces.notification_jobs.detail.get.replace('{organization_id}', CommonAuth.getRealm()).replace('{workspace_id}', workspace_id).replace('{notification_id}', notification_id),
                headers: {
                    Authorization: "Bearer " + CommonAuth.getToken(),
                },
                contentType: "application/json",
                dataType: "json",
            }),
        ]).then(function(results) {
            // Display Menu
            displayMenu('menu_notification_jobs');
            // Display Topic Path
            displayTopicPath([
                {"text": getText("000-94003", "通知ジョブ対象ワークスペース一覧"), "href": location_conf.href.workspaces.notification_jobs.workspaces.replace(/{organization_id}/g, CommonAuth.getRealm())},
                {"text": getText("000-94002", "通知ジョブ一覧"), "href": location_conf.href.workspaces.notification_jobs.list.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id)},
                {"text": getText("000-94021", "通知ジョブ詳細"), "href": location_conf.href.workspaces.notification_jobs.detail.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id).replace(/{notification_id}/g, notification_id)},
            ]);
            display_main(results[1].data);
            finish_onload_progress();
        }).catch((e) => {
            console.log('[ERROR] load_main catch');
            finish_onload_progress_at_error();
            if(typeof e != "undefined") console.log(e);
            return;
        });
    }

    //
    // JSON文字列であればインデント付きで整形し、そうでなければそのまま返す
    //
    function format_as_json_if_possible(value) {
        if (value === null || value === undefined || value === '') {
            return '-';
        }
        try {
            return JSON.stringify(JSON.parse(value), null, 2);
        } catch(e) {
            return value;
        }
    }

    function display_main(job) {
        console.log("[CALL] display_main");

        $('#button_back_to_list').on('click', () => {
            window.location = location_conf.href.workspaces.notification_jobs.list.replace(/{organization_id}/g, CommonAuth.getRealm()).replace(/{workspace_id}/g, workspace_id);
        });

        $('#form_notification_id').text(fn.cv(job.id,'',false));
        $('#form_destination_id').text(fn.cv(job.destination_id,'',false));
        $('#form_destination_name').text(fn.cv(job.destination_name,'',false));
        $('#form_destination_kind').text(fn.cv(job.destination_kind,'',false));
        $('#form_func_id').text(fn.cv(job.func_id,'',false));
        $('#form_notification_status').text(fn.cv(job.notification_status,'',false));
        $('#form_notification_timestamp').text(job.notification_timestamp ? fn.date(new Date(job.notification_timestamp),'yyyy/MM/dd HH:mm:ss') : '-');
        $('#form_http_response_code').text(fn.cv(job.http_response_code,'-',false));
        $('#form_http_response_body').text(format_as_json_if_possible(job.http_response_body));
        if (job.servicenow_method) {
            $('#row_servicenow_method').css('display', '');
            $('#form_servicenow_method').text(job.servicenow_method);
        }
        $('#form_enable_retry').css('display', job.enable_retry ? '' : 'none');
        $('#form_retry_count').text(fn.cv(job.retry_count,'-',false));
        $('#form_retry_count_limit').text(fn.cv(job.retry_count_limit,'-',false));
        $('#form_func_informations').text(JSON.stringify(fn.cv(job.func_informations,{},false), null, 2));
        $('#form_message_informations').text(JSON.stringify(fn.cv(job.message_informations,{},false), null, 2));
        $('#form_create_timestamp').text(fn.date(new Date(job.create_timestamp),'yyyy/MM/dd HH:mm:ss'));
        try { $('#form_last_update_timestamp').text(fn.date(new Date(job.last_update_timestamp),'yyyy/MM/dd HH:mm:ss')) } catch(e) { }
    }
});

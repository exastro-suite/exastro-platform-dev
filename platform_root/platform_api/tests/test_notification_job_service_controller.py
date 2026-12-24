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
from contextlib import closing
from datetime import datetime, timedelta
import json
import ulid

from tests.common import request_parameters, test_common
from common_library.common.libs import queries_bl_notification
from common_library.common import bl_notification_service

from common_library.common.db import DBconnector


def sample_data_notification_job(update={}):
    """通知ジョブ(T_NOTIFICATION_MESSAGE)のサンプルデータを生成するテストヘルパー

    Args:
        update (dict, optional): デフォルト値を上書きする項目. Defaults to {}.

    Returns:
        dict: T_NOTIFICATION_MESSAGEへのINSERTパラメータ
    """
    return {
        **{
            "notification_id": ulid.new().str,
            "destination_id": "test-dest-001",
            "destination_name": "Test Destination",
            "destination_kind": "Mail",
            "destination_informations": json.dumps([{"address_header": {"to": "test@example.com"}}]),
            "conditions": json.dumps({"ita": {"event_type": {"new": True}}}),
            "func_id": "test-func-001",
            "func_informations": json.dumps({"event_type": "new"}),
            "message_informations": json.dumps({"title": "Test Subject", "message": "Test Body"}),
            "notification_status": "Successful",
            "notification_timestamp": datetime.now(),
            "http_response_code": 200,
            "http_response_body": "OK",
            "enable_retry": 1,
            "retry_count_limit": 3,
            "retry_count": 0,
            "create_user": "unittest-user01",
            "last_update_user": "unittest-user01",
            "create_timestamp": datetime.now(),
            "last_update_timestamp": datetime.now(),
        },
        **update
    }


def create_notification_job(organization_id, workspace_id, notification_job):
    """通知ジョブ(T_NOTIFICATION_MESSAGE)をDBへ直接登録するテストヘルパー

    通知ジョブを登録するAPIが無いため、テストデータはDBへ直接INSERTする。
    CREATE_TIMESTAMP / LAST_UPDATE_TIMESTAMPはDEFAULT定義を持つカラムだが、
    日付範囲フィルタ・ソートのテストのために明示的に指定した値で登録する。

    Args:
        organization_id (str): オーガナイゼーションID
        workspace_id (str): ワークスペースID
        notification_job (dict): sample_data_notification_jobで生成したデータ

    Returns:
        dict: 登録した通知ジョブのデータ
    """
    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO T_NOTIFICATION_MESSAGE (
                    NOTIFICATION_ID, DESTINATION_ID, DESTINATION_NAME, DESTINATION_KIND, DESTINATION_INFORMATIONS,
                    CONDITIONS, FUNC_ID, FUNC_INFORMATIONS, MESSAGE_INFORMATIONS, NOTIFICATION_STATUS,
                    NOTIFICATION_TIMESTAMP, HTTP_RESPONSE_CODE, HTTP_RESPONSE_BODY,
                    ENABLE_RETRY, RETRY_COUNT_LIMIT, RETRY_COUNT, CREATE_USER, LAST_UPDATE_USER,
                    CREATE_TIMESTAMP, LAST_UPDATE_TIMESTAMP
                ) VALUES (
                    %(notification_id)s, %(destination_id)s, %(destination_name)s, %(destination_kind)s, %(destination_informations)s,
                    %(conditions)s, %(func_id)s, %(func_informations)s, %(message_informations)s, %(notification_status)s,
                    %(notification_timestamp)s, %(http_response_code)s, %(http_response_body)s,
                    %(enable_retry)s, %(retry_count_limit)s, %(retry_count)s, %(create_user)s, %(last_update_user)s,
                    %(create_timestamp)s, %(last_update_timestamp)s
                )
                """,
                notification_job)
        conn.commit()

    return notification_job


def create_notification_jobs_for_list(organization_id, workspace_id):
    """一覧取得(フィルタ・ソート)のテスト用に、項目の異なる3件の通知ジョブを登録するテストヘルパー

    Args:
        organization_id (str): オーガナイゼーションID
        workspace_id (str): ワークスペースID

    Returns:
        list[dict]: 登録した通知ジョブのデータ(登録順)
    """
    base_time = datetime(2026, 1, 1, 10, 0, 0)

    return [
        create_notification_job(organization_id, workspace_id, sample_data_notification_job({
            "destination_id": "dest-mail-01",
            "destination_name": "Mail Destination Alpha",
            "destination_kind": "Mail",
            "func_id": "func-01",
            "func_informations": json.dumps({"event_type": "new"}),
            "notification_status": "Successful",
            "http_response_code": 200,
            "http_response_body": "OK-Alpha",
            "retry_count": 0,
            "notification_timestamp": base_time,
            "create_timestamp": base_time,
            "last_update_timestamp": base_time,
        })),
        create_notification_job(organization_id, workspace_id, sample_data_notification_job({
            "destination_id": "dest-sn-01",
            "destination_name": "ServiceNow Destination Beta",
            "destination_kind": "ServiceNow",
            "func_id": "func-02",
            "func_informations": json.dumps({"event_type": "update", "_servicenow_sys_id": "sys-id-001"}),
            "notification_status": "Failed",
            "http_response_code": 500,
            "http_response_body": "Error-Beta",
            "retry_count": 2,
            "notification_timestamp": None,
            "create_timestamp": base_time + timedelta(days=1),
            "last_update_timestamp": base_time + timedelta(days=1),
        })),
        create_notification_job(organization_id, workspace_id, sample_data_notification_job({
            "destination_id": "dest-webhook-01",
            "destination_name": "Webhook Destination Gamma",
            "destination_kind": "Webhook",
            "func_id": "func-03",
            "func_informations": json.dumps({"event_type": "new"}),
            "notification_status": "Successful",
            "http_response_code": 200,
            "http_response_body": "OK-Gamma",
            "retry_count": 1,
            "notification_timestamp": base_time + timedelta(days=2),
            "create_timestamp": base_time + timedelta(days=2),
            "last_update_timestamp": base_time + timedelta(days=2),
        })),
    ]


def test_notification_job_get(connexion_client):
    """公開API: 通知ジョブ取得(ID指定)のテスト

    検証内容:
        1. 正常系 … 登録した通知ジョブが返り、各項目が登録内容と一致すること
        2. 存在しないID … 404になること
        3. DBエラー … 500になること

    Args:
        connexion_client: connexionのテストクライアント
    """
    organization = test_common.create_organization(connexion_client)
    workspace = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-01', organization['user_id'])

    # 前提: 通知ジョブを登録
    notification_job = create_notification_job(
        organization['organization_id'], workspace['workspace_id'], sample_data_notification_job())

    with test_common.requsts_mocker_default():
        #
        # ケース: 正常系
        #
        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs/{notification_job['notification_id']}",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 200
        data = response.json["data"]
        assert data["id"] == notification_job["notification_id"]
        assert data["destination_id"] == notification_job["destination_id"]
        assert data["destination_name"] == notification_job["destination_name"]
        assert data["destination_kind"] == notification_job["destination_kind"]
        assert data["func_id"] == notification_job["func_id"]
        # JSON文字列の項目はオブジェクトに変換されて返ること
        assert data["func_informations"] == json.loads(notification_job["func_informations"])
        assert data["message_informations"] == json.loads(notification_job["message_informations"])
        assert data["notification_status"] == notification_job["notification_status"]
        assert data["http_response_code"] == notification_job["http_response_code"]
        assert data["http_response_body"] == notification_job["http_response_body"]
        # destination_kindがServiceNow以外ではservicenow_methodはNoneであること
        assert data["servicenow_method"] is None
        # ENABLE_RETRY=1 は True で返ること
        assert data["enable_retry"] is True
        assert data["retry_count_limit"] == notification_job["retry_count_limit"]
        assert data["retry_count"] == notification_job["retry_count"]
        assert data["create_user"] == notification_job["create_user"]
        assert data["last_update_user"] == notification_job["last_update_user"]
        # 送信先の接続情報(DESTINATION_INFORMATIONS)は返さないこと
        assert "destination_informations" not in data

        #
        # ケース: 存在しないID（→ 404）
        #
        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs/not-exists-notification-id",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 404
        assert response.json["result"] == "404-35002"

    #
    # ケース: DBエラー（→ 500）
    #
    with test_common.requsts_mocker_default(), \
            test_common.pymysql_execute_raise_exception_mocker(queries_bl_notification.SQL_QUERY_NOTIFICATION_MESSAGE_BY_ID, Exception("DB Error Test")):
        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs/{notification_job['notification_id']}",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 500


def test_notification_job_get_nullable(connexion_client):
    """公開API: 通知ジョブ取得(ID指定)のテスト（未送信・任意項目なし）

    未送信(Unsent)でJSON項目・送信日時が未設定、リトライ無効の通知ジョブを取得した場合、
    該当項目がnull / Falseで返ることを検証する。

    Args:
        connexion_client: connexionのテストクライアント
    """
    organization = test_common.create_organization(connexion_client)
    workspace = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-01', organization['user_id'])

    # 前提: 任意項目が未設定の通知ジョブを登録
    notification_job = create_notification_job(
        organization['organization_id'], workspace['workspace_id'],
        sample_data_notification_job({
            "func_informations": None,
            "message_informations": None,
            "notification_status": "Unsent",
            "notification_timestamp": None,
            "http_response_code": None,
            "http_response_body": None,
            "enable_retry": 0,
        }))

    with test_common.requsts_mocker_default():
        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs/{notification_job['notification_id']}",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 200
        data = response.json["data"]
        assert data["id"] == notification_job["notification_id"]
        assert data["notification_status"] == "Unsent"
        assert data["func_informations"] is None
        assert data["message_informations"] is None
        assert data["notification_timestamp"] is None
        assert data["http_response_code"] is None
        assert data["http_response_body"] is None
        # ENABLE_RETRY=0 は False で返ること
        assert data["enable_retry"] is False


def test_notification_job_get_other_workspace(connexion_client):
    """公開API: 通知ジョブ取得(ID指定)のテスト（別ワークスペースの通知ジョブを指定）

    workspace1に登録した通知ジョブを、workspace2のパスから取得しようとすると
    404になること（ワークスペース間で参照できないこと）を検証する。

    Args:
        connexion_client: connexionのテストクライアント
    """
    organization = test_common.create_organization(connexion_client)
    # 同一オーガナイゼーション内に2つのワークスペースを用意
    workspace1 = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-01', organization['user_id'])
    workspace2 = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-02', organization['user_id'])

    # 前提: workspace1に通知ジョブを登録
    notification_job = create_notification_job(
        organization['organization_id'], workspace1['workspace_id'], sample_data_notification_job())

    with test_common.requsts_mocker_default():
        #
        # ケース: 別ワークスペース(workspace2)のパスから取得（→ 404）
        #
        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace2['workspace_id']}/notification-jobs/{notification_job['notification_id']}",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 404


def test_notification_job_get_servicenow_method(connexion_client):
    """公開API: 通知ジョブ取得(ID指定)のテスト（servicenow_methodの判定）

    destination_kindがServiceNowの場合、func_informationsの予約キー _servicenow_sys_id の有無により
    servicenow_methodが"PATCH"/"POST"になることを検証する。

    Args:
        connexion_client: connexionのテストクライアント
    """
    organization = test_common.create_organization(connexion_client)
    workspace = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-01', organization['user_id'])

    with test_common.requsts_mocker_default():
        #
        # ケース: _servicenow_sys_id が指定されている場合 → "PATCH"
        #
        notification_job_update = create_notification_job(
            organization['organization_id'], workspace['workspace_id'], sample_data_notification_job({
                "destination_kind": "ServiceNow",
                "func_informations": json.dumps({"event_type": "update", "_servicenow_sys_id": "sys-id-001"}),
            }))

        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs/{notification_job_update['notification_id']}",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 200
        assert response.json["data"]["servicenow_method"] == "PATCH"

        #
        # ケース: _servicenow_sys_id が指定されていない場合 → "POST"
        #
        notification_job_insert = create_notification_job(
            organization['organization_id'], workspace['workspace_id'], sample_data_notification_job({
                "destination_kind": "ServiceNow",
                "func_informations": json.dumps({"event_type": "new"}),
            }))

        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs/{notification_job_insert['notification_id']}",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 200
        assert response.json["data"]["servicenow_method"] == "POST"

        #
        # ケース: func_informationsが未設定の場合 → "POST"
        #
        notification_job_no_func_informations = create_notification_job(
            organization['organization_id'], workspace['workspace_id'], sample_data_notification_job({
                "destination_kind": "ServiceNow",
                "func_informations": None,
            }))

        response = connexion_client.get(
            f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs/{notification_job_no_func_informations['notification_id']}",
            content_type='application/json',
            headers=request_parameters.request_headers(organization['user_id']))

        assert response.status_code == 200
        assert response.json["data"]["servicenow_method"] == "POST"


def test_notification_job_list_filters(connexion_client):
    """公開API: 通知ジョブ一覧取得のテスト（絞り込み条件）

    3件（Mail/ServiceNow/Webhook、ステータス・応答コード・リトライ回数・日時が異なる）の
    通知ジョブを登録し、各絞り込み条件で該当する件数・内容が返ることを検証する。

    Args:
        connexion_client: connexionのテストクライアント
    """
    organization = test_common.create_organization(connexion_client)
    workspace = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-01', organization['user_id'])

    mail_job, servicenow_job, webhook_job = create_notification_jobs_for_list(
        organization['organization_id'], workspace['workspace_id'])

    list_url = f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs"
    headers = request_parameters.request_headers(organization['user_id'])

    def _list(query_string):
        response = connexion_client.get(list_url, content_type='application/json', headers=headers, query_string=query_string)
        assert response.status_code == 200
        return response.json["data"]

    with test_common.requsts_mocker_default():
        #
        # 絞り込み無し: 登録した3件が返ること
        #
        data = _list({})
        assert data["total"] == 3
        assert {row["id"] for row in data["data"]} == {mail_job["notification_id"], servicenow_job["notification_id"], webhook_job["notification_id"]}
        # servicenow_methodは一覧でも返ること(notification_job_rowsetは詳細取得と共通)
        rows_by_id = {row["id"]: row for row in data["data"]}
        assert rows_by_id[mail_job["notification_id"]]["servicenow_method"] is None
        assert rows_by_id[servicenow_job["notification_id"]]["servicenow_method"] == "PATCH"
        assert rows_by_id[webhook_job["notification_id"]]["servicenow_method"] is None

        #
        # id: 完全一致
        #
        data = _list({"id": servicenow_job["notification_id"]})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # notification_status: 完全一致
        #
        data = _list({"notification_status": "Failed"})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # func_id: 完全一致
        #
        data = _list({"func_id": webhook_job["func_id"]})
        assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"]]

        #
        # destination_id: 完全一致
        #
        data = _list({"destination_id": mail_job["destination_id"]})
        assert [row["id"] for row in data["data"]] == [mail_job["notification_id"]]

        #
        # destination_name: 部分一致
        #
        data = _list({"destination_name": "Destination"})
        assert data["total"] == 3
        data = _list({"destination_name": "Beta"})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # destination_kind: 完全一致
        #
        data = _list({"destination_kind": "ServiceNow"})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # http_response_code: 完全一致
        #
        data = _list({"http_response_code": 500})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # http_response_body: 部分一致
        #
        data = _list({"http_response_body": "Gamma"})
        assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"]]

        #
        # retry_count: 完全一致
        #
        data = _list({"retry_count": 2})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # from_date/to_date: CREATE_TIMESTAMPの範囲
        #
        data = _list({"from_date": "2026-01-02T00:00:00", "to_date": "2026-01-02T23:59:59"})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # notification_from_date/notification_to_date: NOTIFICATION_TIMESTAMPの範囲
        # (servicenow_jobはNOTIFICATION_TIMESTAMPがNoneのため対象外になること)
        #
        data = _list({"notification_from_date": "2026-01-01T00:00:00", "notification_to_date": "2026-01-03T23:59:59"})
        assert {row["id"] for row in data["data"]} == {mail_job["notification_id"], webhook_job["notification_id"]}

        #
        # last_update_from_date/last_update_to_date: LAST_UPDATE_TIMESTAMPの範囲
        #
        data = _list({"last_update_from_date": "2026-01-03T00:00:00", "last_update_to_date": "2026-01-03T23:59:59"})
        assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"]]

        #
        # 複数条件のAND条件
        #
        data = _list({"destination_kind": "Mail", "notification_status": "Successful"})
        assert [row["id"] for row in data["data"]] == [mail_job["notification_id"]]

        #
        # 一致しない条件: 0件
        #
        data = _list({"destination_id": "not-exists-destination-id"})
        assert data["total"] == 0
        assert data["data"] == []


def test_notification_job_list_sort_and_pagination(connexion_client):
    """公開API: 通知ジョブ一覧取得のテスト（並び替え・ページング）

    検証内容:
        1. デフォルト(sort_key未指定) … create_timestamp降順で返ること
        2. sort_key, sort_order指定 … 指定した項目・順序で返ること
        3. 許可リストに無いsort_key … SQLインジェクション対策のデフォルト(create_timestamp)にフォールバックすること
        4. page_size, current_page … 指定したページングで返ること

    Args:
        connexion_client: connexionのテストクライアント
    """
    organization = test_common.create_organization(connexion_client)
    workspace = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-01', organization['user_id'])

    mail_job, servicenow_job, webhook_job = create_notification_jobs_for_list(
        organization['organization_id'], workspace['workspace_id'])

    list_url = f"/api/{organization['organization_id']}/platform/workspaces/{workspace['workspace_id']}/notification-jobs"
    headers = request_parameters.request_headers(organization['user_id'])

    def _list(query_string):
        response = connexion_client.get(list_url, content_type='application/json', headers=headers, query_string=query_string)
        assert response.status_code == 200
        return response.json["data"]

    with test_common.requsts_mocker_default():
        #
        # デフォルト: create_timestamp降順(登録順の逆)
        #
        data = _list({})
        assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"], servicenow_job["notification_id"], mail_job["notification_id"]]

        #
        # sort_key=destination_name, sort_order=asc: Alpha, Beta, Gammaの順
        #
        data = _list({"sort_key": "destination_name", "sort_order": "asc"})
        assert [row["id"] for row in data["data"]] == [mail_job["notification_id"], servicenow_job["notification_id"], webhook_job["notification_id"]]

        #
        # sort_key=http_response_code, sort_order=desc: 500, 200, 200(登録順を保持)の順
        #
        data = _list({"sort_key": "http_response_code", "sort_order": "desc"})
        assert data["data"][0]["id"] == servicenow_job["notification_id"]

        #
        # sort_key=notification_timestamp(NULL混在): ASCではNULL(servicenow_job)が先頭、DESCではNULLが末尾になること
        #
        data = _list({"sort_key": "notification_timestamp", "sort_order": "asc"})
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"], mail_job["notification_id"], webhook_job["notification_id"]]

        data = _list({"sort_key": "notification_timestamp", "sort_order": "desc"})
        assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"], mail_job["notification_id"], servicenow_job["notification_id"]]

        #
        # sort_key=last_update_timestamp, sort_order=asc: 登録順(mail, servicenow, webhook)
        #
        data = _list({"sort_key": "last_update_timestamp", "sort_order": "asc"})
        assert [row["id"] for row in data["data"]] == [mail_job["notification_id"], servicenow_job["notification_id"], webhook_job["notification_id"]]

        #
        # page_size, current_page: 1件目のみ(create_timestamp降順の先頭)
        #
        data = _list({"page_size": 1, "current_page": 1})
        assert data["total"] == 3
        assert data["page"] == 1
        assert data["page_size"] == 1
        assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"]]

        #
        # page_size, current_page: 2ページ目
        #
        data = _list({"page_size": 1, "current_page": 2})
        assert data["page"] == 2
        assert [row["id"] for row in data["data"]] == [servicenow_job["notification_id"]]

        #
        # page_sizeの上限(100)を超える指定は100件に固定されること
        #
        data = _list({"page_size": 1000})
        assert data["page_size"] == 100
        assert data["total"] == 3
        assert len(data["data"]) == 3


def test_notification_job_list_sort_key_allow_list(connexion_client):
    """common_library.bl_notification_service.notification_job_list()のテスト（ソート項目の許可リスト）

    OpenAPIのsort_keyはenumで許可された値に制限されるため、API経由ではSQLインジェクションを狙う値を
    渡すことはできない。bl_notification_service.notification_job_list()の許可リストによるフォールバックは
    内部呼び出し時の防御であるため、関数を直接呼び出して検証する。

    Args:
        connexion_client: connexionのテストクライアント
    """
    organization = test_common.create_organization(connexion_client)
    workspace = test_common.create_workspace(connexion_client, organization['organization_id'], 'workspace-01', organization['user_id'])

    mail_job, servicenow_job, webhook_job = create_notification_jobs_for_list(
        organization['organization_id'], workspace['workspace_id'])

    # 許可リストに無いsort_key: 例外を起こさず、デフォルト(create_timestamp)にフォールバックすること
    data = bl_notification_service.notification_job_list(
        organization['organization_id'], workspace['workspace_id'],
        sort_key="NOTIFICATION_ID; DROP TABLE T_NOTIFICATION_MESSAGE", sort_order="desc")

    assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"], servicenow_job["notification_id"], mail_job["notification_id"]]

    # テーブルが実際に残っていること(DROP TABLEが実行されていないこと)
    assert bl_notification_service.notification_job_get(
        organization['organization_id'], workspace['workspace_id'], mail_job["notification_id"])["id"] == mail_job["notification_id"]

    # 許可リストに無いsort_order: デフォルト(desc)にフォールバックすること
    data = bl_notification_service.notification_job_list(
        organization['organization_id'], workspace['workspace_id'], sort_order="NOTIFICATION_ID; DROP TABLE T_NOTIFICATION_MESSAGE")

    assert [row["id"] for row in data["data"]] == [webhook_job["notification_id"], servicenow_job["notification_id"], mail_job["notification_id"]]

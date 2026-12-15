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
#
"""
Request ID module
    flask-log-request-id (Flask 3 非対応: flask._app_ctx_stack を使用) の代替。
    以下の互換 API を提供する。
        RequestID(app)       : リクエストごとに request-id を g に保存する Flask 拡張
        current_request_id() : 現在の request-id を返す (コンテキスト外は None)
"""
import uuid

from flask import g, has_app_context, request

G_OBJECT_ATTRIBUTE = 'log_request_id'


def _parse_amazon_elb_trace_id():
    """X-Amzn-Trace-Id ヘッダーから Self / Root を取得する"""
    header = request.headers.get('X-Amzn-Trace-Id', '')
    params = dict(x.split('=', 1) if '=' in x else (x, None) for x in header.split(';'))
    return params.get('Self') or params.get('Root')


def _parse_request_id():
    """リクエストヘッダーから request-id を取得する (見つからない場合は None)"""
    for header_name in ('X-Request-ID', 'X-Correlation-ID'):
        value = request.headers.get(header_name, '').strip()
        if value:
            return value
    return _parse_amazon_elb_trace_id()


def current_request_id():
    """現在の request-id を返す。Flask のアプリケーションコンテキスト外、または未設定の場合は None"""
    if not has_app_context():
        return None
    return g.get(G_OBJECT_ATTRIBUTE, None)


class RequestID(object):
    """リクエストごとに request-id を解析または生成して g に保存する Flask 拡張"""

    def __init__(self, app=None):
        if app is not None:
            self.init_app(app)

    def init_app(self, app):
        @app.before_request
        def _persist_request_id():
            setattr(g, G_OBJECT_ATTRIBUTE, _parse_request_id() or str(uuid.uuid4()))

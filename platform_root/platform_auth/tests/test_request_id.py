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
"""common_library.common.request_id のテスト
"""
import uuid

import pytest
from flask import Flask

from common_library.common.request_id import RequestID, current_request_id


@pytest.fixture
def client():
    """test client of the flask app with RequestID - RequestIDを登録したflask appのtest client

    Returns:
        FlaskClient: test client. Route "/" returns current_request_id() as text
            - test client。"/" は current_request_id() を文字列で返す
    """
    app = Flask(__name__)
    RequestID(app)

    @app.route("/")
    def index():
        return str(current_request_id())

    return app.test_client()


def test_x_request_id(client):
    """X-Request-ID header is used - X-Request-IDヘッダーの値が使われる"""
    assert client.get("/", headers={"X-Request-ID": "req-1"}).text == "req-1"


def test_x_request_id_is_stripped(client):
    """Whitespace around the header value is removed - ヘッダー値の前後の空白は除去される"""
    assert client.get("/", headers={"X-Request-ID": "  req-1  "}).text == "req-1"


def test_x_correlation_id(client):
    """X-Correlation-ID header is used when X-Request-ID is not set
        - X-Request-IDが無い場合はX-Correlation-IDヘッダーの値が使われる"""
    assert client.get("/", headers={"X-Correlation-ID": "cor-1"}).text == "cor-1"


def test_x_request_id_takes_priority(client):
    """X-Request-ID takes priority over X-Correlation-ID
        - X-Request-IDはX-Correlation-IDより優先される"""
    headers = {"X-Request-ID": "req-1", "X-Correlation-ID": "cor-1"}
    assert client.get("/", headers=headers).text == "req-1"


@pytest.mark.parametrize("trace_id, expected", [
    ("Root=1-root;Self=1-self", "1-self"),
    ("Root=1-root", "1-root"),
])
def test_amazon_trace_id(client, trace_id, expected):
    """Self is used first, then Root, from X-Amzn-Trace-Id
        - X-Amzn-Trace-IdはSelf、無ければRootが使われる"""
    assert client.get("/", headers={"X-Amzn-Trace-Id": trace_id}).text == expected


@pytest.mark.parametrize("headers", [
    {},
    {"X-Request-ID": "   "},
    {"X-Amzn-Trace-Id": "Foo=bar"},
])
def test_generated_when_not_found(client, headers):
    """A uuid is generated when no header value is available
        - 使えるヘッダー値が無い場合はuuidが生成される"""
    request_id = client.get("/", headers=headers).text
    assert str(uuid.UUID(request_id)) == request_id


def test_generated_id_differs_per_request(client):
    """A different id is generated for each request - リクエストごとに異なるidが生成される"""
    assert client.get("/").text != client.get("/").text


def test_outside_context_is_none():
    """None is returned outside of the flask context - flaskのコンテキスト外ではNoneを返す"""
    assert current_request_id() is None


def test_none_when_request_id_not_registered():
    """None is returned when RequestID is not registered to the app
        - RequestIDを登録していないappではNoneを返す"""
    app = Flask(__name__)
    with app.test_request_context("/"):
        assert current_request_id() is None


def test_init_app():
    """init_app() can be used instead of the constructor - コンストラクタの代わりにinit_app()でも登録できる"""
    app = Flask(__name__)
    RequestID().init_app(app)
    with app.test_request_context("/", headers={"X-Request-ID": "req-1"}):
        app.preprocess_request()
        assert current_request_id() == "req-1"

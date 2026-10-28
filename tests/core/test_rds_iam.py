import ssl
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine

from app.core.rds_iam import (
    attach_rds_iam_auth,
    generate_rds_auth_token,
    make_rds_iam_do_connect,
    rds_ssl_connect_args,
    should_use_rds_iam_auth,
)


class _FakeAsyncEngine:
    """Stand-in for AsyncEngine: attach_rds_iam_auth only ever touches `.sync_engine`."""

    def __init__(self, sync_engine):
        self.sync_engine = sync_engine


def test_should_use_rds_iam_auth_when_resolved_url_points_at_rds_host():
    assert should_use_rds_iam_auth(
        database_url="postgresql+asyncpg://app_user@medscribe-db.cluster-xyz.rds.amazonaws.com:5432/postgres",
        rds_host="medscribe-db.cluster-xyz.rds.amazonaws.com",
        rds_iam_auth=True,
    )


def test_should_use_rds_iam_auth_false_when_database_url_overridden_to_local_postgres():
    # Mirrors docker-compose.yml pinning DATABASE_URL to the local `postgres` service even
    # though RDS_HOST is present in .env - IAM/TLS wiring must not activate here.
    assert not should_use_rds_iam_auth(
        database_url="postgresql+asyncpg://medscribe:medscribe@postgres:5432/medscribe",
        rds_host="medscribe-db.cluster-xyz.rds.amazonaws.com",
        rds_iam_auth=True,
    )


def test_should_use_rds_iam_auth_false_when_rds_host_unset():
    assert not should_use_rds_iam_auth(
        database_url="postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe",
        rds_host=None,
        rds_iam_auth=True,
    )


def test_should_use_rds_iam_auth_false_when_flag_disabled():
    assert not should_use_rds_iam_auth(
        database_url="postgresql+asyncpg://app_user@medscribe-db.cluster-xyz.rds.amazonaws.com:5432/postgres",
        rds_host="medscribe-db.cluster-xyz.rds.amazonaws.com",
        rds_iam_auth=False,
    )


def test_generate_rds_auth_token_calls_boto3_with_expected_args_no_network_call():
    with patch("app.core.rds_iam.boto3.client") as make_client:
        client = MagicMock()
        client.generate_db_auth_token.return_value = "iam-token-abc"
        make_client.return_value = client

        token = generate_rds_auth_token(
            host="medscribe-db.cluster-xyz.ap-south-1.rds.amazonaws.com",
            port=5432,
            username="app_user",
            region="ap-south-1",
            access_key="AKIA...",
            secret_key="secret",
        )

        make_client.assert_called_once_with(
            "rds", region_name="ap-south-1", aws_access_key_id="AKIA...", aws_secret_access_key="secret"
        )
        client.generate_db_auth_token.assert_called_once_with(
            DBHostname="medscribe-db.cluster-xyz.ap-south-1.rds.amazonaws.com",
            Port=5432,
            DBUsername="app_user",
            Region="ap-south-1",
        )
        assert token == "iam-token-abc"


def test_do_connect_callback_injects_token_into_cparams():
    with patch("app.core.rds_iam.boto3.client") as make_client:
        client = MagicMock()
        client.generate_db_auth_token.return_value = "fresh-token"
        make_client.return_value = client

        do_connect = make_rds_iam_do_connect(
            host="medscribe-db.cluster-xyz.ap-south-1.rds.amazonaws.com", port=5432, username="postgres", region="ap-south-1"
        )

        cparams = {"host": "medscribe-db.cluster-xyz.ap-south-1.rds.amazonaws.com", "user": "postgres"}
        do_connect(dialect=None, conn_rec=None, cargs=[], cparams=cparams)

        assert cparams["password"] == "fresh-token"


def test_do_connect_regenerates_a_fresh_token_on_every_connection_not_cached():
    with patch("app.core.rds_iam.boto3.client") as make_client:
        client = MagicMock()
        client.generate_db_auth_token.side_effect = ["token-1", "token-2"]
        make_client.return_value = client

        do_connect = make_rds_iam_do_connect(host="h", port=5432, username="u", region="ap-south-1")
        cparams_a: dict = {}
        cparams_b: dict = {}
        do_connect(None, None, [], cparams_a)
        do_connect(None, None, [], cparams_b)

        assert cparams_a["password"] == "token-1"
        assert cparams_b["password"] == "token-2"
        assert client.generate_db_auth_token.call_count == 2


def test_rds_ssl_connect_args_true_returns_ssl_context():
    args = rds_ssl_connect_args(True)
    assert isinstance(args["ssl"], ssl.SSLContext)


def test_rds_ssl_connect_args_false_returns_empty_dict():
    assert rds_ssl_connect_args(False) == {}


def test_attach_rds_iam_auth_registers_do_connect_without_error():
    # This is exactly the wiring Alembic's separately-created engine was missing before
    # this fix: registering a do_connect listener must succeed on any engine, not just
    # the app's own. A real engine (sqlite, stdlib-only) proves the event name/target are
    # valid - `do_connect` previously failed silently by simply never being attached.
    sync_engine = create_engine("sqlite:///:memory:")
    fake_async_engine = _FakeAsyncEngine(sync_engine)

    attach_rds_iam_auth(fake_async_engine, host="h", port=5432, username="u", region="ap-south-1")


def test_attach_rds_iam_auth_uses_generate_rds_auth_token_for_new_connections():
    sync_engine = create_engine("sqlite:///:memory:")
    fake_async_engine = _FakeAsyncEngine(sync_engine)

    with patch("app.core.rds_iam.boto3.client") as make_client:
        client = MagicMock()
        client.generate_db_auth_token.return_value = "attached-token"
        make_client.return_value = client

        attach_rds_iam_auth(
            fake_async_engine, host="h", port=5432, username="u", region="ap-south-1", access_key="AKIA", secret_key="s"
        )

        # Fire the just-registered listener the way SQLAlchemy invokes do_connect
        # internally, without needing a real DBAPI connection. `do_connect` is a
        # DialectEvents event - dispatched via the dialect, not the engine itself.
        cparams: dict = {}
        for fn in sync_engine.dialect.dispatch.do_connect:
            fn(sync_engine.dialect, None, [], cparams)

        assert cparams["password"] == "attached-token"

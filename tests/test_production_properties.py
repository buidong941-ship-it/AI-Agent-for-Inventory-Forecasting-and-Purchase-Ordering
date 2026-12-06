"""Bất biến từ lỗi đã phát hiện: quyền, tiền, gửi trùng, dữ liệu và giao nhận."""
import json
import math
import tempfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from src.auth import Identity, authenticate, password_hash
from src.config import get_settings
from src.service import GuardrailError, InventoryService
from src.agent.tools import TOOL_NAMES


def tiny_service(path=":memory:"):
    s = InventoryService(str(path), get_settings(app_mode="demo", weekly_budget=1000), as_of="2026-01-04")
    s.conn.execute("INSERT INTO products(sku_id,name,unit,pack_size,shelf_life_days,abc_class) VALUES ('S','Sữa','hộp',1,365,'A')")
    s.conn.execute("INSERT INTO suppliers(supplier_id,name,contact_channel,contact_value) VALUES ('N','NCC','email','n@example.com')")
    s.conn.execute("INSERT INTO supplier_products(supplier_id,sku_id,cost_price,lead_time_days) VALUES ('N','S',10,1)")
    s.conn.execute("INSERT INTO inventory_snapshots VALUES ('S','2026-01-04',10,0,0)")
    s.conn.execute("INSERT INTO purchase_orders(po_id,plan_id,supplier_id,status,created_at,total_amount,budget_week) "
                   "VALUES ('P','L','N','draft','2026-01-05',100,'2026-01-05')")
    s.conn.execute("INSERT INTO po_lines(po_id,sku_id,suggested_qty,final_qty,received_qty,unit_cost,pack_size,unit) "
                   "VALUES ('P','S',10,10,0,10,1,'hộp')")
    s.conn.commit()
    return s


@given(st.floats(max_value=-0.00001, allow_nan=False, allow_infinity=False) | st.sampled_from([math.nan, math.inf, -math.inf]) | st.booleans())
def test_invalid_quantities_never_change_money_or_stock(qty):
    s = tiny_service()
    try:
        with pytest.raises(GuardrailError):
            s.update_po_line('P', 'S', qty)
        assert s.get_po('P')['total_amount'] == 100
        assert s.get_po('P')['lines'][0]['final_qty'] == 10
        assert not len(s.po_history())
    finally:
        s.close()


@given(st.text(max_size=30).filter(lambda x: x not in ('unit', 'pack', 'thùng')))
def test_unknown_units_never_fall_back_to_units(unit):
    s = tiny_service()
    try:
        with pytest.raises(GuardrailError):
            s.update_po_line('P', 'S', 1, unit)
        assert s.get_po('P')['total_amount'] == 100
    finally:
        s.close()


@given(st.integers(min_value=1, max_value=29))
def test_budget_covers_other_plans(increase):
    s = tiny_service()
    try:
        s.conn.execute("INSERT INTO purchase_orders(po_id,plan_id,status,total_amount,budget_week) VALUES ('OTHER','OTHER','sent',900,'2026-01-05')")
        s.conn.commit()
        with pytest.raises(GuardrailError):
            s.update_po_line('P', 'S', 10 + increase)
        assert s.budget_committed() == 1000
    finally:
        s.close()


@given(st.sampled_from(['viewer', 'buyer', 'warehouse']))
def test_non_managers_never_approve(role):
    assert not Identity('user', role).can('approve')
    assert not Identity('user', role).can('config')


def test_api_rejects_spoofed_user_header(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app
    monkeypatch.setenv('APP_MODE', 'production')
    with TestClient(app) as client:
        for path in ['/inventory', '/purchase-orders']:
            assert client.get(path, headers={'X-User': 'manager'}).status_code == 401
        assert client.post('/purchase-orders/P/approve', headers={'X-User': 'manager'}).status_code == 401


def test_api_identity_comes_from_credentials(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app
    monkeypatch.setenv('APP_MODE', 'production')
    monkeypatch.setenv('AUTH_USERS', json.dumps({'read': {'role': 'viewer', 'password_hash': password_hash('test-secret')}}))
    with TestClient(app) as client:
        assert client.post('/purchase-orders/P/approve', auth=('read', 'test-secret'),
                           headers={'X-User': 'manager'}).status_code == 403
        assert client.post('/purchase-orders/P/approve', auth=('read', 'wrong')).status_code == 401


@given(st.sampled_from([0, -1, math.inf, math.nan]))
def test_invalid_master_data_rolls_back_all_rows(value):
    import pandas as pd
    s = tiny_service()
    try:
        before = s.products().copy()
        with pytest.raises(GuardrailError):
            s.update_master_data('products', pd.DataFrame([{'sku_id': 'S', 'pack_size': value}]), 'manager')
        assert s.products().equals(before)
    finally:
        s.close()


@given(st.sampled_from([math.inf, math.nan, -1.0]))
def test_invalid_config_rolls_back_previous_fields(value):
    s = tiny_service()
    try:
        before = s.get_config()
        with pytest.raises(GuardrailError):
            s.set_config({'weekly_budget': 2000, 'service_level_A': value}, 'manager')
        assert s.get_config() == before
        assert s.conn.execute('SELECT COUNT(*) FROM app_config').fetchone()[0] == 0
    finally:
        s.close()


def test_export_is_not_a_supplier_send(tmp_path):
    s = tiny_service()
    s.settings.outbox_dir = str(tmp_path)
    s.approve('P', 'manager')
    s.settings.app_mode = 'production'
    s.settings.max_data_age_days = 10000
    try:
        assert s.send_po_to_supplier('P', actor='manager')['status'] == 'exported'
        assert s.get_po('P')['status'] == 'approved'
        assert s.current_inventory().loc['S', 'on_order'] == 0
    finally:
        s.close()


def test_concurrent_dispatch_has_one_effect(tmp_path):
    path = tmp_path / 'concurrent.db'
    s = tiny_service(path)
    s.settings.outbox_dir = str(tmp_path / 'outbox')
    s.approve('P', 'manager')
    s.close()
    def send(_):
        worker = InventoryService(str(path), get_settings(app_mode='demo', outbox_dir=str(tmp_path / 'outbox')), as_of='2026-01-04')
        try:
            worker.send_po_to_supplier('P', actor='manager')
            return True
        except GuardrailError:
            return False
        finally:
            worker.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(send, range(2))) == 1
    check = InventoryService(str(path), get_settings(app_mode='demo'), as_of='2026-01-04')
    try:
        assert check.current_inventory().loc['S', 'on_order'] == 10
        assert len(check.po_history('P').query("event == 'sent'")) == 1
    finally:
        check.close()


@given(st.lists(st.text(alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789', min_size=16, max_size=16), min_size=1, max_size=30, unique=True))
@settings(max_examples=15, deadline=None)
def test_telegram_batch_callbacks_fit_protocol(po_ids):
    from src.notify.telegram_bot import TelegramBot
    s = tiny_service()
    class HTTP:
        def __init__(self):
            self.payloads = []
        def post(self, url, json=None, **kwargs):
            from types import SimpleNamespace
            self.payloads.append(json)
            return SimpleNamespace(json=lambda: {'ok': True, 'result': {'message_id': 1}})
    http = HTTP()
    bot = TelegramBot('test', '1', service_factory=lambda: s, http=http, close_service=False)
    for po_id in po_ids:
        s.conn.execute("INSERT INTO purchase_orders(po_id,status,total_amount) VALUES (?,'draft',0)", (po_id,))
    s.conn.commit()
    # Cùng một PO lặp trong đợt vẫn phải tạo callback ngắn; không đọc dữ liệu giả.
    bot.po_card = lambda service, po_id: po_id
    try:
        bot.send_approval_request(po_ids, 'Đề xuất')
        for message in http.payloads:
            for row in message.get('reply_markup', {}).get('inline_keyboard', []):
                assert all(len(button['callback_data'].encode()) <= 64 for button in row)
    finally:
        s.close()


class OrderLifecycle(RuleBasedStateMachine):
    """Sinh chuỗi sửa/duyệt/hủy/gửi bất kỳ và đối chiếu mô hình trạng thái độc lập."""
    def __init__(self):
        super().__init__()
        self.directory = tempfile.TemporaryDirectory()
        self.service = tiny_service()
        self.service.settings.outbox_dir = self.directory.name
        self.status, self.qty, self.incoming = 'draft', 10, 0

    @rule(qty=st.integers(min_value=0, max_value=30))
    def edit(self, qty):
        if self.status != 'draft':
            with pytest.raises(GuardrailError):
                self.service.update_po_line('P', 'S', qty)
        else:
            self.service.update_po_line('P', 'S', qty)
            self.qty = qty

    @rule()
    def approve(self):
        if self.status == 'draft':
            self.service.approve('P', 'manager')
            self.status = 'approved'
        else:
            with pytest.raises(GuardrailError):
                self.service.approve('P', 'manager')

    @rule()
    def reject(self):
        if self.status in ('draft', 'approved'):
            self.service.reject('P', 'manager')
            self.status = 'cancelled'
        else:
            with pytest.raises(GuardrailError):
                self.service.reject('P', 'manager')

    @rule()
    def send(self):
        if self.status == 'approved':
            self.service.send_po_to_supplier('P', actor='manager')
            self.status, self.incoming = 'sent', self.qty
        else:
            with pytest.raises(GuardrailError):
                self.service.send_po_to_supplier('P', actor='manager')

    @invariant()
    def money_stock_and_state_agree(self):
        po = self.service.get_po('P')
        assert po['status'] == self.status
        assert po['total_amount'] == self.qty * 10
        assert po['lines'][0]['final_qty'] == self.qty
        assert self.service.current_inventory().loc['S', 'on_order'] == self.incoming

    def teardown(self):
        self.service.close()
        self.directory.cleanup()


TestOrderLifecycle = OrderLifecycle.TestCase
TestOrderLifecycle.settings = settings(max_examples=25, stateful_step_count=20, deadline=None)


@given(st.lists(st.integers(min_value=1, max_value=5), min_size=2, max_size=5), st.sampled_from([1, 10, 1000]))
@settings(max_examples=20, deadline=None)
def test_receipt_partitions_conserve_stock_and_replay_is_noop(parts, divisor):
    from decimal import Decimal
    s = tiny_service()
    with tempfile.TemporaryDirectory() as directory:
        s.settings.outbox_dir = directory
        try:
            total = float(sum(Decimal(n) / divisor for n in parts))
            parts = [float(Decimal(n) / divisor) for n in parts]
            s.update_po_line('P', 'S', total)
            s.approve('P', 'manager')
            s.send_po_to_supplier('P', actor='manager')
            received = Decimal(0)
            for index, qty in enumerate(parts):
                token = f'R{index}'
                result = s.record_receipt('P', {'S': qty}, receipt_id=token)
                received += Decimal(str(qty))
                assert result['status'] == ('received' if received == Decimal(str(total)) else 'sent')
                assert s.record_receipt('P', {'S': qty}, receipt_id=token)['replayed']
                inventory = s.current_inventory().loc['S']
                assert inventory['on_hand'] == pytest.approx(10 + float(received))
                assert inventory['on_order'] == pytest.approx(float(Decimal(str(total)) - received))
            assert s.conn.execute('SELECT SUM(qty) FROM inventory_events').fetchone()[0] == pytest.approx(total)
        finally:
            s.close()


@given(st.lists(st.integers(min_value=0, max_value=1000), min_size=1, max_size=10))
@settings(max_examples=20, deadline=None)
def test_csv_replay_and_late_corrections_never_duplicate_sales(quantities):
    import pandas as pd
    from src.etl.connectors import import_rows
    s = tiny_service()
    try:
        data = pd.DataFrame([{'id': str(i), 'sku_id': 'S', 'sold_at': '2026-01-02', 'qty': qty, 'unit_price': 10}
                             for i, qty in enumerate(quantities)])
        import_rows(s.conn, {'sales': data})
        import_rows(s.conn, {'sales': data})
        assert s.conn.execute('SELECT COUNT(*) FROM sales').fetchone()[0] == len(quantities)
        assert s.conn.execute('SELECT SUM(qty) FROM sales').fetchone()[0] == sum(quantities)
        data.loc[0, 'qty'] = 7
        import_rows(s.conn, {'sales': data})
        assert s.conn.execute('SELECT COUNT(*) FROM sales').fetchone()[0] == len(quantities)
        assert s.conn.execute('SELECT SUM(qty) FROM sales').fetchone()[0] == sum(quantities[1:]) + 7
    finally:
        s.close()


@given(st.sampled_from([math.nan, math.inf, -1]))
def test_bad_csv_rows_never_leave_partial_imports(bad):
    import pandas as pd
    from src.etl.connectors import ConnectorError, import_rows
    s = tiny_service()
    try:
        frame = pd.DataFrame([{'id': 'a', 'sku_id': 'S', 'sold_at': '2026-01-04', 'qty': 1, 'unit_price': 10},
                              {'id': 'b', 'sku_id': 'S', 'sold_at': '2026-01-04', 'qty': bad, 'unit_price': 10}])
        with pytest.raises(ConnectorError, match='3'):
            import_rows(s.conn, {'sales': frame})
        assert s.conn.execute('SELECT COUNT(*) FROM sales').fetchone()[0] == 0
    finally:
        s.close()


def test_production_receipts_leave_historical_snapshot_unchanged(tmp_path):
    s = tiny_service()
    s.settings.app_mode = 'production'
    s.settings.outbox_dir = str(tmp_path)
    try:
        s.approve('P', 'manager', expected_version=0)
        s.send_po_to_supplier('P', actor='manager')
        s.reconcile_dispatch('P', True, 'manager', 'NCC xác nhận nhận file')
        s.record_receipt('P', {'S': 3}, receipt_id='r')
        old = s.conn.execute("SELECT on_hand,on_order FROM inventory_snapshots WHERE snapshot_date='2026-01-04'").fetchone()
        assert tuple(old) == (10, 0)
        assert s.current_inventory().loc['S', 'on_hand'] == 13
        assert s.current_inventory().loc['S', 'on_order'] == 7
    finally:
        s.close()


def test_weekly_replay_does_not_repeat_planning_or_notifications(service):
    from src.notify.channels import ConsoleNotifier
    from src.workflows import run_weekly
    notifier = ConsoleNotifier()
    first = run_weekly(service, notifier=notifier)
    orders, messages = len(service.list_pos()), len(notifier.sent)
    second = run_weekly(service, notifier=notifier)
    assert second['replayed'] and second['pending'] == first['pending']
    assert len(service.list_pos()) == orders and len(notifier.sent) == messages


@given(st.integers(min_value=0, max_value=9))
def test_old_approval_versions_never_authorize_changed_orders(qty):
    s = tiny_service()
    try:
        s.update_po_line('P', 'S', qty)
        with pytest.raises(GuardrailError, match='thay đổi'):
            s.approve('P', 'manager', expected_version=0)
        assert s.get_po('P')['status'] == 'draft'
    finally:
        s.close()


@given(st.integers(min_value=1, max_value=29))
@settings(max_examples=10, deadline=None)
def test_backup_restore_preserves_business_state_and_never_overwrites(qty):
    from pathlib import Path
    from src.operations import backup, restore
    s = tiny_service()
    try:
        s.update_po_line('P', 'S', qty)
        with tempfile.TemporaryDirectory() as directory:
            saved, restored = Path(directory) / 'backup.db', Path(directory) / 'restored.db'
            backup(s.conn, str(saved))
            restore(str(saved), str(restored))
            copy = InventoryService(str(restored), get_settings(app_mode='demo'), as_of='2026-01-04')
            try:
                assert copy.get_po('P')['total_amount'] == qty * 10
                assert copy.get_po('P')['lines'][0]['final_qty'] == qty
                assert copy.current_inventory().equals(s.current_inventory())
            finally:
                copy.close()
            before = restored.read_bytes()
            with pytest.raises(ValueError):
                restore(str(saved), str(restored))
            assert restored.read_bytes() == before
            with saved.open('ab') as file:
                file.write(b'corrupted')
            with pytest.raises(ValueError, match='Checksum'):
                restore(str(saved), str(Path(directory) / 'bad.db'))
    finally:
        s.close()


@given(st.sampled_from(['sales', 'inventory', 'products', 'selection']))
@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_forecast_cache_preserves_outputs_and_invalidates_on_input_changes(service, changed):
    import pandas as pd
    original = service.run_forecast(force=True)
    expected = service.forecasts(original['run_id'])
    cached = service.run_forecast()
    assert cached['cached'] and cached['run_id'] == original['run_id']
    pd.testing.assert_frame_equal(service.forecasts(cached['run_id']), expected)
    if changed == 'sales':
        service.conn.execute('UPDATE sales SET qty=qty+1 WHERE id=(SELECT MIN(id) FROM sales)')
    elif changed == 'inventory':
        service.conn.execute('UPDATE inventory_snapshots SET on_hand=on_hand+1 WHERE rowid=(SELECT MAX(rowid) FROM inventory_snapshots)')
    elif changed == 'products':
        service.conn.execute("UPDATE products SET category='Nhóm mới' WHERE rowid=(SELECT MIN(rowid) FROM products)")
    else:
        service.conn.execute("INSERT OR REPLACE INTO model_selection VALUES ('smooth','ma4',0,'now')")
    service.conn.commit()
    fresh = service.run_forecast()
    assert not fresh['cached'] and fresh['run_id'] != original['run_id']


@given(st.integers(min_value=1, max_value=26))
@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_forecast_horizons_do_not_confuse_the_active_plan(service, horizon):
    one = service.run_forecast(horizon=1)
    other = service.run_forecast(horizon=horizon)
    active = service.run_forecast(horizon=1)
    assert active['cached'] and active['run_id'] == one['run_id']
    assert service.latest_run_id() == one['run_id']
    assert service.forecasts()['horizon'].max() == 1


@given(st.integers(min_value=1, max_value=99999))
@settings(max_examples=10, deadline=None)
def test_csv_reader_preserves_leading_zero_transaction_ids(number):
    import pandas as pd
    from pathlib import Path
    from src.etl.connectors import CSVConnector
    with tempfile.TemporaryDirectory() as directory:
        key = '000' + str(number)
        pd.DataFrame([{'id': key, 'sku_id': 'S', 'sold_at': '2026-01-04', 'qty': 1, 'unit_price': 10}]).to_csv(
            Path(directory) / 'sales.csv', index=False)
        assert CSVConnector(directory).fetch(None)['sales']['id'].tolist() == [key]


@given(st.text(alphabet='abcdefghijklmnopqrstuvwxyz', min_size=1, max_size=20))
def test_telegram_username_never_grants_permission(username):
    from src.notify.telegram_bot import TelegramBot
    bot = TelegramBot('test', '-123', allowed_users=username, http=object())
    assert not bot.is_authorized({'id': 999, 'username': username}, '-123', strict=True)
    assert not bot.is_authorized({'id': 999, 'username': username}, '-123')


def test_telegram_update_deduplicates_across_bot_restarts(service):
    from test_telegram_bot import make_bot, msg
    bot, http = make_bot(service)
    update = msg('/help', uid=12345)
    http.updates = [update]
    assert not bot.poll_once()[0].get('replayed')
    restarted, restarted_http = make_bot(service)
    restarted_http.updates = [update]
    assert restarted.poll_once() == [{'replayed': True}]
    assert not restarted_http.messages()


@given(st.integers(min_value=20001, max_value=30000))
@settings(max_examples=5, deadline=None)
def test_large_audit_outputs_remain_complete_valid_json(length):
    s = tiny_service()
    try:
        evidence = {'text': 'x' * length, 'amount': 123456}
        s.log('R', 'tool_call', 'get_inventory_status', out=evidence)
        raw = s.conn.execute('SELECT output_json FROM agent_logs').fetchone()[0]
        assert json.loads(raw) == evidence
    finally:
        s.close()


@given(st.sampled_from([math.nan, math.inf, -1.0]))
@settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_invalid_forecasts_never_become_purchase_inputs(service, monkeypatch, bad):
    import pandas as pd
    import src.forecasting.engine as engine
    def invalid(Y, classes, selection, h, ctx, **kwargs):
        return pd.DataFrame([{'sku_id': Y.columns[0], 'period_start': '2026-01-05', 'horizon': 1,
                               'yhat': bad, 'yhat_lower': 0, 'yhat_upper': 10, 'model_name': 'invalid'}])
    before = service.conn.execute('SELECT COUNT(*) FROM forecast_runs').fetchone()[0]
    monkeypatch.setattr(engine, 'forecast_skus', invalid)
    with pytest.raises(GuardrailError, match='giá trị'):
        service.run_forecast(force=True)
    assert service.conn.execute('SELECT COUNT(*) FROM forecast_runs').fetchone()[0] == before


@given(st.text(max_size=80).filter(lambda value: value not in TOOL_NAMES))
@settings(max_examples=20, deadline=None)
def test_unknown_agent_tools_never_change_order_or_stock(name):
    from src.agent.tools import AgentToolkit
    s = tiny_service()
    try:
        before = s.current_inventory().copy()
        _, error = AgentToolkit(s).dispatch(name, {'po_id': 'P', 'qty': 1000, 'user': 'manager'})
        assert error
        assert s.get_po('P')['status'] == 'draft'
        assert s.get_po('P')['total_amount'] == 100
        assert s.current_inventory().equals(before)
    finally:
        s.close()


@given(st.integers(min_value=1, max_value=90), st.integers(min_value=0, max_value=100))
@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_indexed_history_matches_store_sales_totals(service, days, item):
    products = service.products()['sku_id'].tolist()
    sku = products[item % len(products)]
    raw = service.sales(days)
    expected = raw[raw['sku_id'] == sku]['qty'].sum()
    actual = service.sales_history(sku, days)
    assert actual['total'] == pytest.approx(expected)
    assert actual['daily_avg'] == pytest.approx(round(expected / days, 2))
    assert len(actual['last_7_days']) == min(days, 7)


@given(st.floats(min_value=0.00001, max_value=0.00049, allow_nan=False, allow_infinity=False))
def test_display_rounding_never_disables_shelf_life_guard(daily):
    s = tiny_service()
    try:
        s.conn.execute("UPDATE products SET shelf_life_days=30")
        s.conn.execute("UPDATE inventory_snapshots SET on_hand=0")
        s.conn.execute("UPDATE po_lines SET reason_json=?", (json.dumps({'forecast_daily': 0, 'forecast_daily_raw': daily}),))
        s.conn.commit()
        with pytest.raises(GuardrailError, match='hạn dùng'):
            s.approve('P', 'manager')
        assert s.get_po('P')['status'] == 'draft'
    finally:
        s.close()


@given(st.text(min_size=20, max_size=80))
@settings(max_examples=5, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_source_bundle_excludes_credentials_and_runtime_data(tmp_path, monkeypatch, canary):
    import importlib.util
    import io
    import zipfile
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / 'kaggle' / 'build_kernel.py'
    spec = importlib.util.spec_from_file_location('source_packaging', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / 'src').mkdir(exist_ok=True)
    (tmp_path / '.aws').mkdir(exist_ok=True)
    (tmp_path / 'data').mkdir(exist_ok=True)
    broken = tmp_path / 'src' / 'broken.py'
    broken.unlink(missing_ok=True)
    (tmp_path / 'src' / 'app.py').write_text('print(1)', encoding='utf-8')
    for name in ('.env', 'src/.env', '.aws/credentials', 'data/business.csv'):
        (tmp_path / name).write_text(canary, encoding='utf-8')
    (tmp_path / '.env.example').write_text('AUTH_USERS={}', encoding='utf-8')
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    with zipfile.ZipFile(io.BytesIO(module.build_zip())) as archive:
        assert {'src/app.py', '.env.example'} <= set(archive.namelist())
        assert not {'.env', 'src/.env', '.aws/credentials', 'data/business.csv'} & set(archive.namelist())
        assert all(canary.encode() not in archive.read(name) for name in archive.namelist())
    broken.write_text('if True:\nx = 1\n', encoding='utf-8')
    output = tmp_path / 'kaggle' / 'kernel'
    output.mkdir(parents=True, exist_ok=True)
    metadata = output / 'kernel-metadata.json'
    metadata.write_text('stale metadata', encoding='utf-8')
    monkeypatch.setattr('sys.argv', ['build_kernel.py'])
    with pytest.raises(SyntaxError):
        module.main()
    assert not metadata.exists()

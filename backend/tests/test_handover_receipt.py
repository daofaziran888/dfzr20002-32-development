"""交场回执场景测试：确认出具回执、幂等重送、持续回查、复验冲突、A02回执原样。

场景还原：
1. 接场人送出 A01 确认，网络在回执返回前中断（服务端已实办，接场人没拿到回执）；
2. 值班主管此时重开 A01 的防火验收，复验请求与现场接班签字冲突被驳回；
3. 接场人重新进入交场工作台刷新原编号，核对防火验收与交场手续是否同一办理；
4. 重送原确认时查本次有无实办和补验原因，已出具的 A02 交场回执保持原样。
"""
import copy
import sys
import unittest

import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import exhibition, service_for
from app.store import store

FIRE_CHECKLIST_ID = 4  # 消防安全通道检查（BOOT-A01 防火验收）
A01_HANDOVER_ID = 1
A02_HANDOVER_ID = 2


def reset_handover_processing() -> None:
    """重置回执/复验/核销状态，让每条用例从同一场景基线出发。"""
    store._receipts.clear()
    store._receipt_by_handover.clear()
    store._receipt_seq = 0
    store._rechecks.clear()
    store._recheck_seq = 0
    for item in store.rows("checklist"):
        item.pop("核销状态", None)
        item.pop("验收编号", None)
    for hid in (A01_HANDOVER_ID, A02_HANDOVER_ID):
        handover = store.find("handover", hid)
        handover["status"] = "草稿"
        handover["pending"] = True
        handover["abnormal"] = False
    # 场景基线：A01 四条验收项（含防火验收）全部签收
    for cid in (1, 2, 3, 4):
        item = store.find("checklist", cid)
        item["status"] = "已确认"
        item["pending"] = False
        item["abnormal"] = False
    # A02：验收项5未签收、6已签收（种子场景）
    item5 = store.find("checklist", 5)
    item5["status"] = "待确认"
    item5["pending"] = True
    item5["abnormal"] = False
    item6 = store.find("checklist", 6)
    item6["status"] = "已确认"
    item6["pending"] = False
    item6["abnormal"] = False
    store.rebuild_indices()


def issue_a02_receipt() -> dict:
    """场景前提：A02 的交场回执已经出具。"""
    for cid in (5, 6):
        item = store.find("checklist", cid)
        item["status"] = "已确认"
        item["pending"] = False
    result = exhibition.do_handover(A02_HANDOVER_ID)
    assert result["ok"], f"A02 回执出具失败: {result.get('reason')}"
    return result["receipt"]


class TestHandoverConfirmIssuesReceipt(unittest.TestCase):
    """交场确认成功即出具回执，核销签收关联展位验收编号。"""

    def setUp(self):
        reset_handover_processing()

    def test_confirm_issues_receipt_with_acceptance_no(self):
        result = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(result["ok"], f"交场应成功: {result.get('reason')}")
        self.assertTrue(result["processed"], "首次确认应实际办理")
        self.assertFalse(result["idempotent"])
        receipt = result["receipt"]
        self.assertEqual(receipt["booth_no"], "BOOT-A01")
        self.assertEqual(receipt["登记编号"], "HAND-0001")
        self.assertTrue(receipt["回执编号"].startswith("HJ-"))
        self.assertIn("BOOT-A01", receipt["验收编号"])

    def test_signoffs_written_off_with_acceptance_no(self):
        result = exhibition.do_handover(A01_HANDOVER_ID)
        acceptance_no = result["receipt"]["验收编号"]
        # 核销的签收应关联该展位的验收编号
        for cid in (1, 2, 3, 4):
            item = store.find("checklist", cid)
            self.assertEqual(item.get("核销状态"), "已核销")
            self.assertEqual(item.get("验收编号"), acceptance_no)
        # 回执内嵌核销签收记录，防火验收（消防安全通道检查）在其中
        items = [s["验收条目"] for s in result["receipt"]["核销签收"]]
        self.assertIn("消防安全通道检查", items)
        for signoff in result["receipt"]["核销签收"]:
            self.assertEqual(signoff["验收编号"], acceptance_no)

    def test_workbench_action_also_issues_receipt(self):
        """工作台通用动作「完成交场」与引擎接口形成同一次最终接场。"""
        svc = service_for("handover")
        entry, message = svc.run_action(A01_HANDOVER_ID, "完成交场")
        self.assertIsNotNone(entry, f"工作台完成交场应成功: {message}")
        self.assertEqual(entry["status"], "已确认")
        receipt = store.handover_receipt(A01_HANDOVER_ID)
        self.assertIsNotNone(receipt, "工作台确认后接班人应能查到回执")
        # 再通过引擎接口重送，应幂等返回同一张回执
        resend = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(resend["idempotent"])
        self.assertEqual(resend["receipt"]["回执编号"], receipt["回执编号"])

    def test_withdrawn_handover_cannot_confirm(self):
        handover = store.find("handover", A01_HANDOVER_ID)
        handover["status"] = "已撤回"
        result = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertFalse(result["ok"])
        self.assertIn("已撤回", result["reason"])


class TestHandoverResendIdempotent(unittest.TestCase):
    """一张交场单只形成一次最终接场：重送原确认不重复实办。"""

    def setUp(self):
        reset_handover_processing()

    def test_resend_returns_original_receipt_without_reprocessing(self):
        first = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(first["processed"])
        second = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(second["ok"])
        self.assertTrue(second["idempotent"], "重送应识别为重复请求")
        self.assertFalse(second["processed"], "重送本次无实办")
        self.assertEqual(second["receipt"]["回执编号"], first["receipt"]["回执编号"])
        self.assertEqual(len(store.receipts()), 1, "一张交场单只应出具一张回执")

    def test_resend_reports_recheck_reasons(self):
        """重送原确认时回执与补验原因一并可查。"""
        exhibition.do_handover(A01_HANDOVER_ID)
        exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "消防通道临时堆放物料", "值班主管")
        resend = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(resend["idempotent"])
        reasons = [r["补验原因"] for r in resend["rechecks"]]
        self.assertIn("消防通道临时堆放物料", reasons)


class TestHandoverReceiptQuery(unittest.TestCase):
    """同一交场回执的持续回查：接班人按原编号核对。"""

    def setUp(self):
        reset_handover_processing()

    def test_query_before_issue_offers_continue_entry(self):
        """未出具回执时，回查结果就是按原编号继续办的入口。"""
        result = exhibition.handover_receipt_info(A01_HANDOVER_ID)
        self.assertTrue(result["ok"])
        self.assertFalse(result["issued"])
        self.assertIsNone(result["receipt"])
        self.assertIn("继续办理", result["message"])
        self.assertEqual(result["handover"]["登记编号"], "HAND-0001")

    def test_query_after_issue_shows_same_processing(self):
        """防火验收与现场可搬离的交场手续对应同一办理。"""
        exhibition.do_handover(A01_HANDOVER_ID)
        result = exhibition.handover_receipt_info(A01_HANDOVER_ID)
        self.assertTrue(result["issued"])
        self.assertTrue(result["same_processing"], result["message"])
        receipt = result["receipt"]
        fire = [s for s in result["核销签收"] if s["验收条目"] == "消防安全通道检查"]
        self.assertEqual(len(fire), 1, "防火验收应在核销签收记录中")
        self.assertEqual(fire[0]["验收编号"], receipt["验收编号"])
        # 接班人信息可核对
        self.assertEqual(receipt["接收人员"], "运营维护组")

    def test_query_is_repeatable(self):
        """持续回查：多次查询返回同一张回执。"""
        exhibition.do_handover(A01_HANDOVER_ID)
        first = exhibition.handover_receipt_info(A01_HANDOVER_ID)
        second = exhibition.handover_receipt_info(A01_HANDOVER_ID)
        self.assertEqual(first["receipt"]["回执编号"], second["receipt"]["回执编号"])

    def test_query_unknown_handover(self):
        result = exhibition.handover_receipt_info(9999)
        self.assertFalse(result["ok"])


class TestRecheckConflict(unittest.TestCase):
    """复验请求与现场接班签字的冲突处理。"""

    def setUp(self):
        reset_handover_processing()

    def test_reopen_after_handover_conflicts_and_keeps_receipt(self):
        """交场已确认：重开防火验收被驳回，回执与核销保持原样。"""
        confirm = exhibition.do_handover(A01_HANDOVER_ID)
        receipt_before = copy.deepcopy(confirm["receipt"])

        result = exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "消防通道宽度存疑", "值班主管")
        self.assertFalse(result["ok"])
        self.assertTrue(result["conflict"], "复验请求应与现场接班签字冲突")
        self.assertIn("现场接班签字", result["reason"])
        self.assertEqual(result["recheck"]["status"], "已驳回")
        self.assertEqual(result["recheck"]["补验原因"], "消防通道宽度存疑")

        # 原回执与核销记录原样保留
        receipt_after = store.handover_receipt(A01_HANDOVER_ID)
        self.assertEqual(receipt_after, receipt_before)
        item = store.find("checklist", FIRE_CHECKLIST_ID)
        self.assertEqual(item["status"], "已确认")
        self.assertEqual(item.get("核销状态"), "已核销")

    def test_reopen_before_confirm_blocks_handover_with_reason(self):
        """交场未确认：重开成功，交场被拒并带出补验原因。"""
        result = exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "通道堆放物料需复查", "值班主管")
        self.assertTrue(result["ok"])
        self.assertFalse(result["conflict"])
        self.assertEqual(result["recheck"]["status"], "待复验")
        item = store.find("checklist", FIRE_CHECKLIST_ID)
        self.assertEqual(item["status"], "待确认")

        confirm = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertFalse(confirm["ok"], "复验中的防火验收应拦住交场")
        self.assertIn("通道堆放物料需复查", confirm["reason"])

    def test_recheck_resolved_after_resignoff(self):
        """复验签收后复验请求结案，交场放行。"""
        exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "通道堆放物料需复查", "值班主管")
        signoff = exhibition.signoff_checklist(FIRE_CHECKLIST_ID)
        self.assertTrue(signoff["ok"], f"复验签收应成功: {signoff.get('reason')}")
        self.assertEqual(len(signoff["resolved_rechecks"]), 1)
        self.assertEqual(signoff["resolved_rechecks"][0]["status"], "已复验")

        confirm = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(confirm["ok"], f"复验结案后交场应放行: {confirm.get('reason')}")

    def test_reopen_requires_reason(self):
        result = exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "  ", "值班主管")
        self.assertFalse(result["ok"])
        self.assertIn("补验原因", result["reason"])

    def test_reopen_unsigned_item_rejected(self):
        item = store.find("checklist", FIRE_CHECKLIST_ID)
        item["status"] = "待确认"
        result = exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "原因", "值班主管")
        self.assertFalse(result["ok"])
        self.assertIn("未签收", result["reason"])


class TestOtherBoothReceiptUntouched(unittest.TestCase):
    """A01 的确认/重开/重送不影响已出具的 A02 交场回执。"""

    def setUp(self):
        reset_handover_processing()

    def test_a02_receipt_stays_as_is(self):
        a02_receipt = issue_a02_receipt()
        snapshot = copy.deepcopy(a02_receipt)

        # A01 全流程：确认 → 重开被驳回 → 重送幂等
        exhibition.do_handover(A01_HANDOVER_ID)
        exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "消防通道宽度存疑", "值班主管")
        resend = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(resend["idempotent"])

        current = store.handover_receipt(A02_HANDOVER_ID)
        self.assertEqual(current, snapshot, "A02 交场回执应保持原样")
        self.assertNotEqual(current["验收编号"], resend["receipt"]["验收编号"],
                            "两个展位的验收编号应各自独立")
        # A02 的核销签收仍挂在 A02 的验收编号下
        for cid in (5, 6):
            item = store.find("checklist", cid)
            self.assertEqual(item.get("验收编号"), snapshot["验收编号"])


class TestFullNetworkBreakScenario(unittest.TestCase):
    """完整场景：网络中断 → 重开冲突 → 回查同一办理 → 重送无实办 → A02原样。"""

    def setUp(self):
        reset_handover_processing()

    def test_scenario(self):
        a02_receipt = copy.deepcopy(issue_a02_receipt())

        # 1. 接场人送出 A01 确认；网络在回执返回前中断，但服务端已实办
        confirm = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(confirm["processed"])
        issued_no = confirm["receipt"]["回执编号"]

        # 2. 值班主管重开 A01 防火验收：复验请求与现场接班签字冲突
        reopen = exhibition.reopen_checklist(FIRE_CHECKLIST_ID, "防火间距需复核", "值班主管")
        self.assertTrue(reopen["conflict"])
        self.assertEqual(reopen["recheck"]["status"], "已驳回")

        # 3. 重新进入交场工作台刷新原编号：防火验收与交场手续同一办理
        info = exhibition.handover_receipt_info(A01_HANDOVER_ID)
        self.assertTrue(info["issued"])
        self.assertTrue(info["same_processing"])
        self.assertEqual(info["receipt"]["回执编号"], issued_no)
        fire = [s for s in info["核销签收"] if s["验收条目"] == "消防安全通道检查"]
        self.assertEqual(fire[0]["验收编号"], info["receipt"]["验收编号"])

        # 4. 重送原确认：本次无实办，补验原因可查
        resend = exhibition.do_handover(A01_HANDOVER_ID)
        self.assertTrue(resend["idempotent"])
        self.assertFalse(resend["processed"], "重送本次应无实办")
        self.assertEqual(resend["receipt"]["回执编号"], issued_no)
        reasons = [r["补验原因"] for r in resend["rechecks"]]
        self.assertIn("防火间距需复核", reasons)

        # 5. 已出具的 A02 交场回执原样
        self.assertEqual(store.handover_receipt(A02_HANDOVER_ID), a02_receipt)


if __name__ == "__main__":
    unittest.main(verbosity=2)

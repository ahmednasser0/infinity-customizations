from odoo import http
from odoo.http import request
from odoo.addons.web.controllers.report import ReportController


class InfinityReportController(ReportController):
    """Mark a report printed from the Print button as printed.

    The same PDF is rendered for other reasons too - a quotation sent by
    email renders it to attach to the email - and only a print is to leave
    a copy on the record (see ir.actions.report._pre_render_qweb_pdf in
    models/ir_actions_report.py). /report/download is what the Print button
    calls, and nothing else does.
    """

    @http.route()
    def report_download(self, data, context=None, token=None, readonly=True):
        request.update_context(infinity_print=True)
        return super().report_download(data, context=context, token=token, readonly=readonly)

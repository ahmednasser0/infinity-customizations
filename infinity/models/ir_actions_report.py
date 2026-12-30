from odoo import models


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    def _pre_render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        """A quotation printed from its Print button leaves a copy in its
        chatter - see sale.order._infinity_keep_printed. Only a print: the
        same PDF rendered for an email, or anything else, is left alone."""
        streams, report_type = super()._pre_render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        if report_type == 'pdf' and self.env.context.get('infinity_print'):
            report = self._get_report(report_ref)
            if report.model == 'sale.order' and report.report_name == 'sale.report_saleorder':
                printed = {res_id: entry['stream'].getvalue()
                           for res_id, entry in streams.items()
                           if res_id and entry.get('stream')}
                if printed:
                    self.env['sale.order'].browse(list(printed))._infinity_keep_printed(report, printed)
        return streams, report_type

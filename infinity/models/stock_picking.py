from odoo import api, fields, models


class StockPicking(models.Model):
    """The link back to the Technical Report a transfer came out of.

    Spare parts on a report go one of two ways: the ones ticked Quote are
    charged for and go on a quotation, and the ones left unticked are
    material consumed under the contract and go out on a transfer. This is
    how a report knows which transfers it raised - so pressing the button
    twice opens the one already there instead of sending the parts out
    again.
    """
    _inherit = 'stock.picking'

    infinity_technical_report_id = fields.Many2one(
        'infinity.technical.report', string='Technical Report',
        ondelete='set null', index='btree_not_null', copy=False)

    # The machine's IT Serial Numbers, off the move that sends it out (see
    # stock_move.py), for the page of their own on the transfer - shown only
    # where the order's contract has some.
    infinity_it_serial_number = fields.Text(
        string='IT Serial Numbers', compute='_compute_infinity_it_serial_number')

    @api.depends('move_ids.infinity_it_serial_number')
    def _compute_infinity_it_serial_number(self):
        for picking in self:
            picking.infinity_it_serial_number = next(
                (move.infinity_it_serial_number for move in picking.move_ids
                 if move.infinity_it_serial_number), False)

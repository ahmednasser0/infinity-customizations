from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    fax = fields.Char(string='Fax')

    # The operation type Issue Contract Materials raises its transfers
    # under. It was a name written into the code - 'Contract Material
    # Consumption', on the 'Konica Minolta Main' warehouse - which meant
    # renaming the operation type, or wanting another one, was a change to
    # the module. It is a choice now, made once in the Inventory settings.
    #
    # On the company rather than in a system parameter: an operation type
    # belongs to a company, so each company has to be able to name its own.
    infinity_consumption_picking_type_id = fields.Many2one(
        'stock.picking.type', string='Contract Materials Operation Type')

    # The journal the stock entries of those transfers are posted to. Odoo
    # posts every stock entry to the one Stock Journal on the company; this
    # sends the ones for contract materials somewhere of their own, so they
    # can be read apart from ordinary sales and purchases. Left empty, they
    # go to the Stock Journal like everything else.
    #
    # Only a miscellaneous journal: a stock entry is neither a sale nor a
    # purchase, and a sales or bank journal would number it as one.
    infinity_consumption_journal_id = fields.Many2one(
        'account.journal', string='Contract Materials Journal',
        check_company=True, domain=[('type', '=', 'general')])

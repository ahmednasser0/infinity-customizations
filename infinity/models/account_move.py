from odoo import api, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model_create_multi
    def create(self, vals_list):
        """Post a contract-material stock entry to its own journal.

        stock.move._create_account_move hands its contract-material moves
        over with infinity_stock_journal in the context: the Stock Journal
        Odoo is about to use, and the journal to use instead. Only an entry
        made out for that very Stock Journal is moved, so nothing else
        created on the way - by posting it, say - is touched.

        The note is taken off before Odoo goes on, so it does not travel
        with the records into anything done with them afterwards.
        """
        swap = self.env.context.get('infinity_stock_journal')
        if not swap:
            return super().create(vals_list)
        stock_journal, journal = swap
        for vals in vals_list:
            if 'journal_id' in vals and vals['journal_id'] == stock_journal:
                vals['journal_id'] = journal
        context = dict(self.env.context)
        context.pop('infinity_stock_journal')
        return super(AccountMove, self.with_context(context)).create(vals_list)

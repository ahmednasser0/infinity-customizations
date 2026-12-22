import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Close out the reports that were given a Task Status before there was
    a flag to say so.

    A report is locked once it is closed out, and closed out is read off
    visit_closed. That flag is only set by a save that gives a status, so a
    report whose status was given before the flag existed, and not saved
    since, would still be open to everyone. Settled here, once.
    """
    cr.execute("""
        UPDATE infinity_technical_report
           SET visit_closed = TRUE
         WHERE task_status IS NOT NULL
           AND visit_closed IS NOT TRUE
    """)
    _logger.info('infinity: closed out %d reports that had a Task Status', cr.rowcount)

def migrate(cr, version):
    """Nothing, on purpose.

    1.29 removed the Technical Report Administrator group here, and 1.30
    brought it back. A database going from before 1.29 straight to 1.30
    runs this file and 1.30's in the same upgrade, after the group has
    been loaded again - so removing it here would take away the group
    1.30 has just put back. A database that did get 1.29 has had its
    group removed already, and 1.30 creates it again.
    """

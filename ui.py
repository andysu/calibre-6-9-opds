from calibre.gui2.actions import InterfaceAction


class OPDSClientAction(InterfaceAction):
    """Toolbar action that opens the OPDS Client dialog."""

    name = 'OPDS Client'
    action_spec = (
        'OPDS Client',
        None,
        'Browse OPDS catalog and download books',
        None,
    )
    action_type = 'current'

    def genesis(self):
        from qt.core import QIcon
        icon = QIcon.ic('catalog.png')
        if not icon.isNull():
            self.qaction.setIcon(icon)
        self.qaction.triggered.connect(self.show_dialog)

    def show_dialog(self):
        from calibre_plugins.opds_client.dialog import OPDSDialog
        dlg = OPDSDialog(self.gui, self.qaction.icon())
        dlg.exec()

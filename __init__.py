from calibre.customize import InterfaceActionBase


class OPDSClientPlugin(InterfaceActionBase):
    """Calibre plugin entry point for the OPDS Client."""

    name = 'OPDS Client'
    description = (
        'Browse OPDS 1.2 catalogs (including flibusta.site/opds) '
        'and download books directly into your Calibre library.'
    )
    supported_platforms = ['osx', 'windows', 'linux']
    author = 'Andy'
    version = (0, 1, 0)
    minimum_calibre_version = (6, 0, 0)
    actual_plugin = 'calibre_plugins.opds_client.ui:OPDSClientAction'

    def is_customizable(self):
        return True

    def config_widget(self):
        from calibre_plugins.opds_client.config import ConfigWidget
        return ConfigWidget()

    def save_settings(self, config_widget):
        config_widget.save_settings()

"""Catalog failure/recovery inputs; real product state endpoint, synthetic catalog."""
import json
import sys
import astra_fixture as fixture
from source_expiry_fixture import SourceExpiryFixture


class CatalogRecoveryFixture(SourceExpiryFixture):
    def __init__(self,root):
        super().__init__(root)
        self.catalog_phase=self.root/'catalog-phase.json'
        self.catalog_phase.write_text(json.dumps('unavailable'))

    def state(self):
        value=super().state()
        phase=json.loads(self.catalog_phase.read_text())
        value['local_files']['status']='UNAVAILABLE' if phase=='unavailable' else 'READY'
        value['local_files']['note']='【合成】本地文件目录不可安全读取；不表示没有文件。' if phase=='unavailable' else '【合成】本机目录已读取。'
        if phase in ('unavailable','empty'):
            value['local_files']['entries']=[]
            value['local_files']['folders']=[]
        return value


fixture.AstraFixture=CatalogRecoveryFixture
if __name__=='__main__':
    fixture.serve(sys.argv[1])

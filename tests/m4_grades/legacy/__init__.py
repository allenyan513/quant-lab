"""和旧服务（legends/qc-lab 的 api-quant-lab）逐字节对照的金样本。

    make_seed.py   造一份"旧库"（只到迁移 004 的表结构）：seed.sql。覆盖切换主模型、影子、测试、失败、重试、重复、
                   冲突、还在跑、休市、别的产品、带点的代码
    requests.py    同一批请求，和比较的规则（新服务只许多出约定的新字段）
    capture.py     对着旧服务录下返回值：responses.json（只在本机、有 legends/ 的时候跑；见文件头）

test_legacy_golden.py 把 seed.sql 装进只迁移到 004 的库，再迁移到最新（就像线上库接管时那样），
起新服务，逐个请求和 responses.json 比。
"""

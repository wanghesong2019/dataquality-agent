"""层2 预过滤的动力学形态派生（derive_dynamics）。

dynamics 与 anomaly_type 是两个正交维度：断言类型（what 出了问题）与时间演化形态（how 出问题）。
一期只产 cliff/snapshot——当前检测层 L0 无时序（约束/格式校验→snapshot）、L1 单点 vs 基线
（突变偏离→cliff），多窗口缓慢漂移（erosion）需检测层产多窗口基线，随 v0.4.0 声明式 L1 接入。

所以这里**不是 type 查表**（那会让 type/dynamics 两道硬过滤冗余成死代码），而是读 anomaly.layer。
"""


def derive_dynamics(anomaly) -> str:
    """从异常所在的检测层派生动力学形态：l1（时序偏离）→ cliff，其余 → snapshot。"""
    return "cliff" if anomaly.layer == "l1" else "snapshot"

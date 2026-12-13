"""全服世界地图服务层（worldmap）。

模块分层：
- ``storage.py``：瓦片内容寻址磁盘读写（路径穿越防护 + uuid4 原子替换）
- ``block_colors.py``：Minecraft 原版 + 常用 Create 模组方块 2D 地表色表
- ``anvil_renderer.py``：纯同步 Anvil ``.mca`` 2D 表面解析、坡度阴影瓦片渲染与四叉树金字塔
- ``service.py``：业务编排（固定周期按最新时间覆盖、版本管理与回滚、后台调度器）
"""

# 地图资源与许可

- 记录点来自 Bird Album 物种页面的内嵌 SVG，坐标系固定为 `1000×400`，不使用城市名猜测经纬度。
- 示例 `tools/fixtures/grey-rumped-treeswift-map.html` 仅保留地图区和必要来源说明，记录为 43 点；页面图标的两个圆点不属于记录点。
- 观鸟记录来自 eBird/GBIF，页面注明 CC BY 4.0、截止日期 2024-12-31。记录多不等于鸟多。
- `world-dots.svg` 的源地址为 `https://birdalbum.com/static/world-dots.svg`。目前未找到该文件的独立许可说明，只用于解析与渲染测试，不作为实际共享底图发布。
- 实际共享底图改用 `tools/natural_earth_world.py` 和 Natural Earth `ne_110m_land.geojson` 自绘，来源为 `https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_land.geojson`。Natural Earth 条款：https://www.naturalearthdata.com/about/terms-of-use/ （公共领域，Made with Natural Earth）。
- 本次生成结果为 480×192 RGB565 小端、184320 字节，SHA256 `3e6220113df23219e26f94def17a0d5393558c52fbd985faf0135acf2a9861bd`，CRC32 `f300e9b3`。`world.rgb565` 纳入版本管理，保证离线构建可复现；`scripts/build-firmware.sh` 会校验其尺寸、SHA256 与 CRC32，并通过 `.incbin` 嵌入固件。运行中的详情页不再从 TF 读取共享底图。
- 测试 fixture 只用于解析与渲染验证，不包含在线瓦片、地图服务凭据或运行时网络依赖。

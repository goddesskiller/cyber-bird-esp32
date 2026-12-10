# 2423 种鸟完整资料匹配设计

## 目标

为全部 2423 种合成鸟提供一致的贴纸、中文名、拉丁名、命名者年份与合成音。允许使用有明确依据的同物异名，不因缺少精确学名条目而删鸟；结果页不得出现“暂无资料”。

## 展示范围

本设计的“资料齐全”仅指当前结果页实际展示的内容：中文名、拉丁名、命名者与年份、贴纸和对应合成音。已移除的体长、体重、月份和地点不参与完整性判断。

## 匹配顺序

1. 按规范化拉丁名精确匹配贴纸库的 `species.json` 与 `stickers.json`。
2. 对唯一且完全相同的英文鸟名进行匹配，只接受唯一结果；这部分覆盖 48 种旧学名。
3. 使用下列经分类归并资料核实的 16 个显式别名：
   - `parus minor → Parus cinereus`
   - `pachycephala fulvotincta → Pachycephala calliope`
   - `porphyrio poliocephalus → Porphyrio porphyrio`
   - `chrysococcyx lucidus → Chalcites lucidus`
   - `colluricincla rufogaster → Colluricincla megarhyncha`
   - `cercotrichas coryphoeus → Tychaedon coryphoeus`
   - `pachycephala fuliginosa → Pachycephala pectoralis`
   - `habia cristata → Driophlox cristata`
   - `mirafra affinis → Plocealauda affinis`
   - `bubulcus ibis → Ardea ibis`
   - `lanius melanoleucus → Urolestes melanoleucus`
   - `apus nipalensis → Apus affinis`
   - `cercotrichas signata → Tychaedon signata`
   - `corvus cornix → Corvus corone`
   - `porphyrio melanotus → Porphyrio porphyrio`
   - `cecropis striolata → Cecropis daurica`
4. 中文名优先复用 `include/bird_names_zh.h` 中与原 `speciesIndex` 对应的名称；缺失时再使用贴纸库中文名。由此补齐 `camaroptera brachyura` 的中文名。

禁止模糊匹配、同属猜测、多候选猜测或仅凭相似拼写配对。

## 数据一致性

- 使用别名时，屏幕显示匹配后的新版拉丁名、对应英文名和命名者年份，避免旧拉丁名配上不一致的命名信息。
- 原始 BirdNET 名称与 `speciesIndex` 仅用于查找原合成音和缓存键，不改变 2423 个合成音或 `species-map.json` 的版本。
- 缓存额外保存 `matchScientific`；`scientific` 用于显示，`matchScientific` 用于缓存查询与贴纸读取，旧缓存无该字段时回退到 `scientific`。
- 贴纸库条目必须同时具有有效贴纸文件、页面和新版拉丁资料。
- 主机生成缓存前必须验证上述展示项完整，且贴纸转换后严格为 `224 * 224 * 2` 字节；不完整时拒绝写入缓存，不得用“暂无资料”占位。

## 设备失败处理

- 收到识别结果后，设备先查询缓存。只有缓存命中且中文名、拉丁名、命名者年份、贴纸和 `speciesIndex` 均有效时，才进入结果页。
- 缓存缺失、损坏、资料下载失败、TF 错误、未知物种或重试耗尽时，返回纯雷达页，不进入缺资料结果页。
- 低置信度候选仍沿用原有重试和播放阈值；是否展示完整资料不改变播放逻辑。
- 保持现有雷达、REC/AI/STBY、动画服务、结果页布局及 GPIO18 行为。

## 验证

- 单元测试覆盖精确匹配、唯一英文名匹配、16 个显式别名、中文名补齐、未知物种拒绝及缓存不完整拒绝。
- 对全部 2423 个映射条目运行资源覆盖检查，证明每种都有新版拉丁名、中文名、命名者年份、贴纸文件和合成音索引。
- 验证设备只有完整缓存才进入结果页，缓存失败返回雷达。
- 运行全部现有回归、固件构建与烧录；实机抽查精确匹配鸟和使用别名的鸟，确认无“暂无资料”、错图或错音。

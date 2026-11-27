# MU300 Fusion 0.1.0-preview.2

一条源码集成分支，包含三个项目各自的源码和 Git 历史。

| 源码位置 | 用途 |
|---|---|
| 仓库根目录 | kanoqwq MU300 平台，U30 Air／M3、F50、V50 |
| `platforms/u30pro/` | kanoqwq Pro 平台，U30 Pro／F50 Pro |
| `upstream/dikeckaan/` | dikeckaan 的完整源码与待合并 PR 的集成结果，保留原构建入口，供单独对照 |

根目录与 Pro 目录固定到同一个共享安装器提交。运行 `git submodule update --init --recursive` 取回两个入口引用的工具。各平台继续核验自己的镜像、驱动、启动容器和安装器。两边默认尝试 OpenWrt 5 次，保留现有显式设置。融合版升级使用对应的本地 OTA 包。

## 统一构建入口

```sh
python3 tools/fusion-build.py plan
python3 tools/fusion-build.py check --model 'U30 Air' --workspace /path/to/openwrt-build
python3 tools/fusion-build.py package --model all --workspace /path/to/openwrt-build
```

省略型号时处理所有目标。使用多个 `--model` 可选出一组目标；U30 Air 和 M3 会合并到同一次 MU300 打包。机型型号如 MU5352、MU5358 和 MU3356 可以直接传入。按 UMS9620 的 6.18 与 UMS9632 的 6.12 调用现有构建器。工作区输入与默认路径不同的，传入 `--mu300-config` 和／或 `--pro-config`。每个目标先通过原生检查，才开始依次组包。该入口使用已经登记的内核、驱动、软件包与安装器产物。准备这些输入时，请使用各平台原有的编译命令和校验流程。

源码中的 5.4、7.2 和 7.3 入口保留用于对照。上游发布树的旧发布脚本及其更新来源只用于原版对照；默认组包矩阵只包含上述两个适配平台。

## 提交与 PR

[逐条集成清单](FUSION-PR-STATUS.md)记录所有 30 个开放 PR 的原始 SHA 和处理结果。完整原始代码随 `mu300-fusion-pr/*` 来源标签保留，直接合入的提交也是本分支祖先。按平台改写的部分单列提交并保留作者署名。合并结果还需要完整组包以及不同机型的实机验收。

#!/usr/bin/env python3
"""公历生日 → 四柱 / 起运 / 大运（薄壳）。

真正的排盘引擎是开源项目 bazi-fortune（gezi71/Ba-zi-skill，MIT 许可，零依赖），
放在 engine/bazi/ 下（逻辑没改，只把注释和提示文字里的直角引号、中间点换掉了），许可证见 engine/LICENSE-bazi-fortune-MIT。
它处理立春年界、节气月界、经度与均时差真太阳时、晚子时口径、中国夏令时情景。

用法：
  python3 paipan.py --date 2001-02-14 --time 13:00 --gender female --city 北京 --format markdown
  python3 paipan.py --date 1990-06-15 --time-range 13:00-15:00 --gender male --longitude 116.4
  python3 paipan.py --help      # 全部参数

拿到四柱和起运岁数后，再交给 ziping_facts.py 出子平事实包。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "engine"))

from bazi.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

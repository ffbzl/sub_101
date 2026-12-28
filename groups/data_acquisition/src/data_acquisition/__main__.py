"""Allow ``python -m data_acquisition`` to open the debug tool."""

from .debug_tool import main

raise SystemExit(main())

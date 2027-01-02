import sys
from release_manager import main
try: main()
except KeyboardInterrupt: print('Exited')
except Exception as e: print('REFUSED:',e,file=sys.stderr);sys.exit(2)

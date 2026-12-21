import sys
text = open(sys.argv[1], 'r', encoding='utf-8').read()
def emit(middle_err):
    chunk = [f'trace frame {i:05d}: state=running register_dump_0x0000_ok\n' for i in range(5000)]
    sys.stderr.write(''.join(chunk))
    sys.stderr.write(middle_err + '\n')
    chunk2 = [f'trace frame {i:05d}: unwind_stack_frame_0x0000_ok\n' for i in range(5000, 10000)]
    sys.stderr.write(''.join(chunk2))
    sys.stderr.write('Aborting after fatal error.\n')
    sys.exit(1)
if 'FAULT_ALPHA' in text:
    emit('CRITICAL_FAULT: invalid opcode X99')
if 'B_ERR' in text:
    emit('MINOR_FAULT: null deref Y11')
print('ok')

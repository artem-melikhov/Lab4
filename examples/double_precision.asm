.text
.global _start
.extern read_hex64, write_hex64, add64, sub64, puts
_start:
    call read_hex64
    bne r3, r0, bad_hex
    mov r8, r1
    mov r9, r2
    call read_hex64
    bne r3, r0, bad_hex
    mov r10, r1
    mov r11, r2
    la r13, results
    mov r1, r8
    mov r2, r9
    mov r3, r10
    mov r4, r11
    call add64
sum_flags:
    adc r12, r0, r0
    stw r1, [r13]
    stw r2, [r13 + 4]
    stw r12, [r13 + 8]
    call write_hex64
    mov r1, r8
    mov r2, r9
    mov r3, r10
    mov r4, r11
    call sub64
difference_flags:
    adc r12, r0, r0
    stw r1, [r13 + 12]
    stw r2, [r13 + 16]
    stw r12, [r13 + 20]
    call write_hex64
    halt
bad_hex:
    la r1, error_message
    call puts
    halt

.data
error_message:
.asciz "Invalid hex.\n"

.bss
.align 4
results:
.space 24

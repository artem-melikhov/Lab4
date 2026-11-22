; Подсчитать целочисленные шаблоны Wrench, прочитать аргументы, проверить их и вывести результат
.text
.global _start
.extern read_line, read_int, format_int, putc, puts
_start:
    la r1, format_buffer
    li r2, 33
    call read_line
    bne r2, r0, format_error
    la r8, format_buffer
    li r9, 0
format_count:
    ldb r5, [r8]
    beq r5, r0, format_count_done
    li r6, 37
    bne r5, r6, format_count_next
    addi r10, r8, 1
    ldb r5, [r10]
    li r6, 45
    bne r5, r6, format_count_digits
    addi r10, r10, 1
format_count_digits:
    ldb r5, [r10]
    addi r7, r5, -48
    li r6, 9
    bltu r6, r7, format_count_suffix
    addi r10, r10, 1
    j format_count_digits
format_count_suffix:
    li r6, 100
    bne r5, r6, format_count_next
    addi r9, r9, 1
    addi r8, r10, 1
    j format_count
format_count_next:
    addi r8, r8, 1
    j format_count
format_count_done:
    beq r9, r0, format_literal
    la r10, arguments
    mov r11, r9
format_read_argument:
    call read_int
    bne r2, r0, format_error
    stw r1, [r10]
    addi r10, r10, 4
    addi r11, r11, -1
    bne r11, r0, format_read_argument

    la r8, format_buffer
    li r10, 0
format_validate:
    ldb r5, [r8]
    beq r5, r0, format_validated
    li r6, 37
    bne r5, r6, format_validate_next
    addi r1, r8, 1
    call parse_spec
    li r5, 2
    beq r4, r5, format_error
    mov r8, r1
    beq r4, r0, format_validate
    addi r10, r10, 1
    j format_validate
format_validate_next:
    addi r8, r8, 1
    j format_validate
format_validated:
    bne r10, r9, format_error
    la r8, format_buffer
    la r9, arguments
format_render:
    ldb r1, [r8]
    beq r1, r0, format_done
    li r5, 37
    beq r1, r5, format_render_spec
    call putc
    addi r8, r8, 1
    j format_render
format_render_spec:
    addi r1, r8, 1
    call parse_spec
    mov r8, r1
    beq r4, r0, format_percent
    mov r10, r3
    mov r11, r2
    ldw r1, [r9]
    addi r9, r9, 4
    la r2, digits_buffer
    call format_int
    mov r12, r1
    mov r13, r2
    bltu r11, r13, format_no_padding
    sub r11, r11, r13
    j format_choose_alignment
format_no_padding:
    li r11, 0
format_choose_alignment:
    li r5, 1
    beq r10, r5, format_left
    li r5, 2
    bne r10, r5, format_spaces
    ldb r5, [r12]
    li r6, 45
    bne r5, r6, format_zeros
    li r1, 45
    call putc
    addi r12, r12, 1
format_zeros:
    li r1, 48
    j format_right_padding
format_spaces:
    li r1, 32
format_right_padding:
    mov r2, r11
    call emit_padding
    mov r1, r12
    call puts
    j format_render
format_left:
    mov r1, r12
    call puts
    li r1, 32
    mov r2, r11
    call emit_padding
    j format_render
format_percent:
    li r1, 37
    call putc
    j format_render
format_literal:
    la r1, format_buffer
    call puts
format_done:
    halt
format_error:
    la r1, error_message
    call puts
    halt

; r1 указывает после знака процента; в r1/r2/r3/r4 возвращаются конец, ширина, флаги и тип
; Флаги: 0 — вправо с пробелами, 1 — влево с пробелами, 2 — вправо с нулями; тип: 0 — %%, 1 — d, 2 — ошибка
parse_spec:
    push r8
    push r9
    push r10
    mov r8, r1
    li r9, 0
    li r10, 0
    ldb r6, [r8]
    li r5, 37
    beq r6, r5, spec_percent
    li r5, 45
    bne r6, r5, spec_zero_flag
    li r10, 1
    addi r8, r8, 1
spec_zero_flag:
    ldb r6, [r8]
    bne r10, r0, spec_digits
    li r5, 48
    bne r6, r5, spec_digits
    li r10, 2
spec_digits:
    addi r7, r6, -48
    li r5, 9
    bltu r5, r7, spec_suffix
    li r5, 429496729
    bltu r5, r9, spec_error
    bne r9, r5, spec_accumulate
    li r5, 5
    bltu r5, r7, spec_error
spec_accumulate:
    li r5, 10
    mul r9, r9, r5
    add r9, r9, r7
    addi r8, r8, 1
    ldb r6, [r8]
    j spec_digits
spec_suffix:
    li r5, 100
    bne r6, r5, spec_error
    addi r1, r8, 1
    mov r2, r9
    mov r3, r10
    li r4, 1
    j spec_return
spec_percent:
    addi r1, r8, 1
    li r2, 0
    li r3, 0
    li r4, 0
    j spec_return
spec_error:
    li r4, 2
spec_return:
    pop r10
    pop r9
    pop r8
    ret

; r1 — байт, r2 — количество; вызовы putc сохраняют регистры, за которые отвечает процедура
emit_padding:
    push ra
    push r8
    push r9
    mov r8, r2
    mov r9, r1
padding_loop:
    beq r8, r0, padding_done
    mov r1, r9
    call putc
    addi r8, r8, -1
    j padding_loop
padding_done:
    pop r9
    pop r8
    pop ra
    ret

.data
error_message:
.asciz "-1\n"

.bss
format_buffer:
.space 33
.align 4
arguments:
.space 64
digits_buffer:
.space 12

; Список ASCII с завершающим NUL: до 16 чисел Int32 и до 191 входного байта перед NUL
.equ MAX_ITEMS, 16
.equ MAX_BYTES, 191
.text
.global _start
.extern getc, putc, puts, format_int
_start:
    la r8, values
    li r9, 0
    li r12, 0
    li r13, 0
sort_read:
    call getc
    beq r1, r0, sort_delimiter
    addi r13, r13, 1
    li r5, MAX_BYTES
    bltu r5, r13, sort_bad
    li r5, 32
    beq r1, r5, sort_delimiter
    bne r12, r0, sort_digit
    li r10, 0
    li r11, 0
    li r12, 1
    li r5, 43
    beq r1, r5, sort_read
    li r5, 45
    bne r1, r5, sort_digit
    li r11, 1
    j sort_read
sort_digit:
    addi r6, r1, -48
    li r5, 9
    bltu r5, r6, sort_bad
    li r5, 214748364
    bltu r5, r10, sort_bad
    bne r10, r5, sort_accumulate
    li r5, 7
    add r5, r5, r11
    bltu r5, r6, sort_bad
sort_accumulate:
    li r5, 10
    mul r10, r10, r5
    add r10, r10, r6
    li r12, 2
    j sort_read
sort_delimiter:
    bne r12, r0, sort_append
    beq r1, r0, sort_ready
    j sort_read
sort_append:
    li r5, 2
    bne r12, r5, sort_bad
    li r5, MAX_ITEMS
    bgeu r9, r5, sort_bad
    beq r11, r0, sort_store
    sub r10, r0, r10
sort_store:
    stw r10, [r8]
    addi r8, r8, 4
    addi r9, r9, 1
    li r12, 0
    beq r1, r0, sort_ready
    j sort_read

; Сортировка знаковых слов вставками; r9 — количество, r10 — индекс внешнего цикла
sort_ready:
    la r8, values
    li r10, 1
sort_outer:
    bgeu r10, r9, sort_print_start
    li r5, 2
    shl r3, r10, r5
    add r11, r8, r3
    ldw r12, [r11]
    mov r13, r10
sort_inner:
    beq r13, r0, sort_insert
    ldw r4, [r11 - 4]
    bge r12, r4, sort_insert
    stw r4, [r11]
    addi r11, r11, -4
    addi r13, r13, -1
    j sort_inner
sort_insert:
    stw r12, [r11]
    addi r10, r10, 1
    j sort_outer

sort_print_start:
    li r10, 0
    mov r11, r8
sort_print:
    bgeu r10, r9, sort_done
    ldw r1, [r11]
    la r2, output_buffer
    call format_int
    call puts
    addi r10, r10, 1
    addi r11, r11, 4
    bgeu r10, r9, sort_done
    li r1, 32
    call putc
    j sort_print
sort_done:
    li r1, 10
    call putc
    halt

sort_bad:
    beq r1, r0, sort_error
    call getc
    j sort_bad
sort_error:
    la r1, error_message
    call puts
    halt

.data
error_message:
.asciz "Invalid list.\n"

.bss
.align 4
values:
.space 64
output_buffer:
.space 12

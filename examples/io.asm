; ABI: r1/r2 — аргументы и результаты; r8…r13 и sp сохраняются при обычном возврате
.text
.global putc, getc, puts, read_line, read_int, print_int, format_int

putc:
    out r1, 1
    ret

getc:
    in r1, 0
    ret

; r1 — адрес C-строки; возвращается r1 = 0
puts:
    push ra
    push r8
    mov r8, r1
puts_loop:
    ldb r1, [r8]
    beq r1, r0, puts_done
    call putc
    addi r8, r8, 1
    j puts_loop
puts_done:
    pop r8
    pop ra
    ret

; r1 — адрес буфера, r2 — ёмкость с учётом NUL; в r1/r2 возвращаются длина и статус
; Статус: 0 — полная строка, 1 — усечение, 2 — нулевая ёмкость или NUL во входной строке
; При усечении или NUL ввод дочитывается до LF; сохранённая часть всегда завершена NUL
read_line:
    beq r2, r0, read_line_bad_capacity
    push ra
    push r8
    push r9
    push r10
    push r11
    mov r8, r1
    addi r9, r2, -1
    li r10, 0
    li r11, 0
    stb r0, [r8]
read_line_next:
    call getc
    li r5, 10
    beq r1, r5, read_line_done
    beq r1, r0, read_line_invalid
    bne r11, r0, read_line_next
    bgeu r10, r9, read_line_truncated
    stb r1, [r8]
    addi r8, r8, 1
    stb r0, [r8]
    addi r10, r10, 1
    j read_line_next
read_line_truncated:
    li r11, 1
    j read_line_next
read_line_invalid:
    li r11, 2
    j read_line_next
read_line_done:
    mov r1, r10
    mov r2, r11
    pop r11
    pop r10
    pop r9
    pop r8
    pop ra
    ret
read_line_bad_capacity:
    li r1, 0
    li r2, 2
    ret

; Читает [+-]?[0-9]+ и LF; в r1/r2 возвращаются Int32 и статус
; Статус 0 — успех, 1 — ошибка с r1 = 0; ошибочный ввод дочитывается до LF
read_int:
    push ra
    push r8
    push r9
    push r10
    push r11
    push r12
    li r8, 0
    li r9, 0
    li r10, 0
    li r11, 0
    li r12, 7
    call getc
    li r5, 45
    beq r1, r5, read_int_negative
    li r5, 43
    beq r1, r5, read_int_next
    j read_int_check
read_int_negative:
    li r9, 1
    li r12, 8
read_int_next:
    call getc
read_int_check:
    li r5, 10
    beq r1, r5, read_int_done
    bne r11, r0, read_int_next
    addi r6, r1, -48
    li r5, 9
    bltu r5, r6, read_int_invalid
    li r5, 214748364
    bltu r5, r8, read_int_invalid
    bne r8, r5, read_int_accumulate
    bltu r12, r6, read_int_invalid
read_int_accumulate:
    li r5, 10
    mul r8, r8, r5
    add r8, r8, r6
    li r10, 1
    j read_int_next
read_int_invalid:
    li r11, 1
    j read_int_next
read_int_done:
    beq r10, r0, read_int_bad
    bne r11, r0, read_int_bad
    beq r9, r0, read_int_result
    sub r8, r0, r8
read_int_result:
    mov r1, r8
    li r2, 0
    j read_int_return
read_int_bad:
    li r1, 0
    li r2, 1
read_int_return:
    pop r12
    pop r11
    pop r10
    pop r9
    pop r8
    pop ra
    ret

; Выводит знаковое число r1 через format_int и puts, затем добавляет LF
; Кадр содержит сохранённый ra и буфер на 12 байтов; вместе с format_int требуется до 28 байтов стека
print_int:
    push ra
    addi sp, sp, -12
    mov r2, sp
    call format_int
    call puts
    li r1, 10
    call putc
    addi sp, sp, 12
    pop ra
    ret

; r1 — знаковое Int32, r2 — адрес рабочего буфера на 12 байтов
; Возвращает r1 — адрес C-строки внутри буфера, r2 — длину; перевод строки не добавляется
format_int:
    push r8
    push r9
    push r10
    addi r8, r2, 11
    stb r0, [r8]
    mov r9, r1
    li r10, 0
    li r2, 0
    bge r1, r0, format_magnitude
    sub r9, r0, r9
    li r10, 1
format_magnitude:
    li r5, 10
format_digit:
    remu r6, r9, r5
    divu r9, r9, r5
    addi r6, r6, 48
    addi r8, r8, -1
    stb r6, [r8]
    addi r2, r2, 1
    bne r9, r0, format_digit
    beq r10, r0, format_done
    li r5, 45
    addi r8, r8, -1
    stb r5, [r8]
    addi r2, r2, 1
format_done:
    mov r1, r8
    pop r10
    pop r9
    pop r8
    ret

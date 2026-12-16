                    cid = phone_customer_id
                    await c.execute(
                        "UPDATE customers SET name=COALESCE($1,name), phone=$2, updated_at=NOW() WHERE id=$3",
                        name, phone, cid
                    )
                else:
                    cid = await c.fetchval(
                        """INSERT INTO customers(name,phone,phone_normalized)
                           VALUES($1,$2,$2) RETURNING id""",
                        name, phone
                    )

                await c.execute(
                    """INSERT INTO customer_channels(customer_id,platform,platform_user_id,username)
                       VALUES($1,$2,$3,$4)
                       ON CONFLICT(platform,platform_user_id) DO UPDATE SET
                         customer_id=EXCLUDED.customer_id,
                         username=COALESCE(EXCLUDED.username,customer_channels.username)""",
                    cid, platform, str(user_id), username
                )

                if vehicle or mileage is not None or vin:
                    existing_vehicle_id = None
                    if vin:
                        existing_vehicle_id = await c.fetchval(
                            "SELECT id FROM vehicles WHERE customer_id=$1 AND vin=$2 ORDER BY id DESC LIMIT 1",
                            cid, vin
                        )
                    if existing_vehicle_id:
                        await c.execute(
                            """UPDATE vehicles SET
                               make_model=COALESCE($1,make_model),
                               mileage_km=COALESCE($2,mileage_km),
                               updated_at=NOW()
                               WHERE id=$3""",
                            vehicle, mileage, existing_vehicle_id
                        )
                    else:
                        await c.execute(
                            """INSERT INTO vehicles(customer_id,make_model,vin,mileage_km)
                               VALUES($1,$2,$3,$4)""",
                            cid, vehicle, vin, mileage
                        )

                await c.execute(
                    "INSERT INTO leads(customer_id,platform,details,complaint) VALUES($1,$2,$3,$4)",
                    cid, platform, details[:8000], complaint
                )
        return True
    except Exception:
        log.exception("Ошибка сохранения заявки в PostgreSQL")
        return False


async def owner_only(message: Message) -> bool:
    if not OWNER_ID:
        await message.answer("Команды CRM закрыты. Добавьте OWNER_TELEGRAM_ID в Railway.")
        return False
    if str(message.from_user.id if message.from_user else "") != OWNER_ID:
        await message.answer("Нет доступа.")
        return False
    return True


@dp.message(Command("myid"))
async def myid(message: Message):
    await message.answer(f"Ваш Telegram ID: {message.from_user.id if message.from_user else 'не определён'}. Укажите его в Railway как OWNER_TELEGRAM_ID.")


@dp.message(Command("stats"))
async def stats(message: Message):
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена. Проверьте DATABASE_URL.")
        return
    async with pool.acquire() as c:
        a = await c.fetchval("SELECT COUNT(*) FROM customers")
        b = await c.fetchval("SELECT COUNT(*) FROM vehicles")
        d = await c.fetchval("SELECT COUNT(*) FROM leads")
        e = await c.fetchval("SELECT COUNT(*) FROM leads WHERE created_at > NOW()-INTERVAL '30 days'")
    await message.answer(f"CRM Din Auto RVK\nКлиентов: {a}\nАвтомобилей: {b}\nЗаявок: {d}\nЗа 30 дней: {e}")


@dp.message(Command("leads"))
async def leads(message: Message):
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена.")
        return
    async with pool.acquire() as c:
        rows = await c.fetch("""SELECT l.id,l.platform,l.details,l.created_at,c.name,c.phone
          FROM leads l JOIN customers c ON c.id=l.customer_id ORDER BY l.created_at DESC LIMIT 10""")
    if not rows:
        await message.answer("Заявок пока нет.")
        return
    out = ["Последние заявки:"]
    for r in rows:
        out.append(f"\n#{r['id']} {r['created_at'].astimezone().strftime('%d.%m %H:%M')} · {r['platform']}\n{r['name'] or 'Имя не указано'} · {r['phone']}\n{r['details'][:500]}")
    await message.answer("\n".join(out)[:3900])


@dp.message(Command("addwork"))
async def add_work(message: Message):
    """Добавить выполненную работу: /addwork телефон | работа | сумма | статус | YYYY-MM-DD следующего ТО"""
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена. Проверьте DATABASE_URL.")
        return
    raw = (message.text or "").partition(" ")[2].strip()
    parts = [x.strip() for x in raw.split("|")]
    if len(parts) < 3 or not parts[0] or not parts[1]:
        await message.answer(
            "Добавление выполненной работы:\n"
            "/addwork телефон | работа | сумма | статус | дата следующего ТО\n\n"
            "Пример:\n/addwork +79373371867 | Замена масла и фильтра | 4500 | выполнено | 2027-06-15\n\n"
            "Сумма и дата следующего ТО необязательны. Если их нет, оставьте поле пустым: телефон | работа | | выполнено |"
        )
        return
    phone = phone_from(parts[0])
    if not phone:
        await message.answer("Не распознал телефон. Укажите номер клиента, например +79991234567.")
        return
    description = parts[1][:1000]
    amount = None
    if len(parts) > 2 and parts[2]:
        try:
            amount = round(float(parts[2].replace(" ", "").replace(",", ".")), 2)
            if amount < 0:
                raise ValueError
        except ValueError:
            await message.answer("Сумма должна быть числом, например 4500 или 4500.50.")
            return
    status = parts[3][:80] if len(parts) > 3 and parts[3] else "выполнено"
    next_date = None
    if len(parts) > 4 and parts[4]:
        try:
            from datetime import date
            next_date = date.fromisoformat(parts[4])
        except ValueError:
            await message.answer("Дата следующего ТО должна быть в формате ГГГГ-ММ-ДД, например 2027-06-15.")
            return
    async with pool.acquire() as c:
        customer = await c.fetchrow("SELECT id FROM customers WHERE phone_normalized=$1", phone)
        if not customer:
            await message.answer("Клиент с таким телефоном не найден. Сначала сохраните его заявку через бота.")
            return
        vehicle = await c.fetchrow("SELECT id FROM vehicles WHERE customer_id=$1 ORDER BY id DESC LIMIT 1", customer["id"])
        vehicle_id = vehicle["id"] if vehicle else None
        await c.execute("""INSERT INTO work_orders(customer_id,vehicle_id,work_description,amount,status,next_service_date)
          VALUES($1,$2,$3,$4,$5,$6)""", customer["id"], vehicle_id, description, amount, status, next_date)
        if vehicle_id:
            await c.execute("UPDATE vehicles SET status=$1, next_service_date=$2, updated_at=NOW() WHERE id=$3",
                            status, next_date, vehicle_id)
    amount_text = f"\nСтоимость: {amount:.2f} руб." if amount is not None else ""
    date_text = f"\nСледующее ТО: {next_date.strftime('%d.%m.%Y')}" if next_date else ""
    await message.answer(f"Запись о работе добавлена в историю клиента.{amount_text}\nСтатус: {status}{date_text}")


@dp.message(Command("car"))
async def car_card(message: Message):
    """Карточка клиента: /car +79991234567 или /car 12 (ID из /clients)."""
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена.")
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "Карточка клиента:\n"
            "Укажите номер телефона или ID клиента из /clients.\n"
            "Пример: /car +79991234567 или /car 12"
        )
        return

    query = parts[1].strip()
    phone = phone_from(query)
    async with pool.acquire() as c:
        if phone:
            customer = await c.fetchrow(
                "SELECT id, name, phone, created_at, updated_at "
                "FROM customers WHERE phone_normalized=$1", phone
            )
        elif query.isdigit():
            customer = await c.fetchrow(
                "SELECT id, name, phone, created_at, updated_at "
                "FROM customers WHERE id=$1", int(query)
            )

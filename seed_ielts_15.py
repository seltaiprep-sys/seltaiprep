import time
from app import app, db, ai_engine, ielts_test_pool_manager
from modules.ielts.listening.generator import ListeningTestGenerator
from modules.ielts.reading.generator import IELTSReadingGenerator
from modules.ielts.writing import create_writing_api

with app.app_context():
    UID = 3  # Valid user id from users table
    w_api = create_writing_api(ai_engine=ai_engine, db=db)

    def gen_listening():
        return ListeningTestGenerator(ai_engine).generate(difficulty='medium', exam='ielts', fast=True)

    def gen_reading():
        t = IELTSReadingGenerator(ai_engine=ai_engine).generate_complete_test('medium')
        return t.to_dict() if hasattr(t, 'to_dict') else t

    def gen_writing():
        return w_api.start_test(difficulty='medium', user_id=str(UID), resume=False, force_new=True)

    plan = [
        ("ielts_listening", gen_listening),
        ("ielts_reading",   gen_reading),
        ("ielts_writing",   gen_writing),
    ]

    for mod, fn in plan:
        print(f"\n=== Seeding 5 fresh tests for {mod} ===", flush=True)
        for i in range(1, 6):
            t0 = time.time()
            try:
                ielts_test_pool_manager.reset_user_progress(UID, module=mod)
                # Use a distinct synthetic user_id per slot so get_or_generate always generates a brand new pool item
                slot_uid = 900000 + i
                res, source, pool_id = ielts_test_pool_manager.get_or_generate(
                    module=mod,
                    difficulty='medium',
                    user_id=slot_uid,
                    generate_fn=fn,
                )
                dt = round(time.time() - t0, 1)
                cnt = ielts_test_pool_manager.get_pool_size(mod)
                print(f"  [{i}/5] source={source} pool_id={pool_id} ({dt}s) | active {mod} pool={cnt}", flush=True)
            except Exception as e:
                db.session.rollback()
                print(f"  [{i}/5] ERROR: {e}", flush=True)

    print("\n🎉 DONE! Final ielts_test_pool counts:", flush=True)
    for mod in ["ielts_listening", "ielts_reading", "ielts_writing"]:
        print(f"  • {mod}: {ielts_test_pool_manager.get_pool_size(mod)} active tests", flush=True)

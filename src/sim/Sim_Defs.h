#ifndef DEFINITIONS_H
#define DEFINITIONS_H

#include<cstdint>
#include<string>
#include<iostream>

#define MLC_TLC_GC_THRESHOLD (false)

#define SET_PRECONDION_TO_UNIFORM_RND (false) // Trace-base WL  
#define MULTI_PROCESS_IO_GEN  (false)
#define ACT_SIMULATION        (false)
	#define ACT_STRESS_CHECK_ENABLE   (false)

#define ERS_CANCEL_ENABLE             (true)
	#define ERS_CANCEL_TO_ENABLE      (true)
	#define ERS_DEFER_SUS_ENABLE      (true)
	// T-ES timeout definition (only used when ERS_CANCEL_TO_ENABLE):
	//   false: original code - a WRITE request waiting in the DRAM queue >= N ms (checked on new request arrival)
	//   true : paper definition - any ERASE (running or suspended) whose first start on the die was >= N ms ago;
	//          while such an erase exists, ALL chips use D-ES. Checked at every suspend decision.
	#define ERS_TO_BY_ERASE_AGE       (false)
	#define ERS_IDEAL_SUS_ENABLE      (false)
	#define ERS_SUS_FAST12            (false)
	// ES resume penalty (only used when ERS_SUS_FAST12):
	//   false: original code - a resumed erase continues at no cost
	//   true : every resume re-asserts the erase pulse for an extra Suspend_Erase_Time (100us) before it makes progress;
	//          if it is suspended again within that time, it has made no progress.
	//          The read that triggers the suspension still pays Suspend_Erase_Time, as in the original code.
	#define ERS_FAST12_RESUME_PENALTY (false)

	#define ADAPTIVE_RPS_SCH_ENABLE   (false)

#define PGM_SUS_ENABLE        (false)



typedef uint64_t sim_time_type;
typedef uint16_t stream_id_type;
typedef sim_time_type data_timestamp_type;

#define INVALID_TIME 18446744073709551615ULL
#define T0 0
#define INVALID_TIME_STAMP 18446744073709551615ULL
#define MAXIMUM_TIME 18446744073709551615ULL
#define ONE_SECOND 1000000000
typedef std::string sim_object_id_type;

#define CurrentTimeStamp Simulator->Time()
#define PRINT_ERROR(MSG) {\
							std::cerr << "ERROR:" ;\
							std::cerr << MSG << std::endl; \
							std::cin.get();\
							exit(1);\
						 }
#define PRINT_ERROR_NO_CIN(MSG) {\
							std::cerr << "ERROR:" ;\
							std::cerr << MSG << std::endl; \
							exit(1);\
						 }

#define PRINT_MESSAGE(M) std::cout << M << std::endl;
#define DEBUG(M) //std::cout<<M<<std::endl;
#define DEBUG2(M) //std::cout<<M<<std::endl;

#define DCACHE_DEBUG(M) (std::cout << "D-CACHE_DEBUG : " << M << std::endl)

#define SIM_TIME_TO_MICROSECONDS_COEFF 1000
#define SIM_TIME_TO_SECONDS_COEFF 1000000000
#define SIM_TIME_TO_MS_COEFF 1000000

#define INCREMENTAL_GC (true)
#define BACK_PRESSUER_BUF_MAG (128)
#define ERS_SUS_DIST_COUNT   (2000)

#define ERS_TIME_PER_LOOP (1000000)

#define ACT_SMALL_DIV (2000)
#define ACT_LARGE_DIV  (24)
#define ACT_STRESS_TO (10000000000)


extern sim_time_type gnACTLargeReadCount;
extern sim_time_type gnACTLargeWriteCount;
extern sim_time_type gnACTSmallReadCount;

extern bool READ_PRIO_SCH;

extern size_t gnERSSuspendOffCount;
extern unsigned int ERS_SUS_TO_Time_MS; 	   
extern unsigned int ACT_MAG_COUNT;

extern size_t gnErsSusToCount[];


extern size_t gnERSSusCount;
extern size_t gnDefERSCount;
extern size_t gnTotalERSCount;

// Erase age statistics (age = finish time - first start time on die, includes the 5ms erase itself)
#define ERS_AGE_BUCKETS (6)                    // <8, 8-16, 16-32, 32-64, 64-128, >=128 ms
extern size_t gnErsAgeHist[ERS_AGE_BUCKETS];
extern sim_time_type gnErsAgeMax;
extern size_t gnErsAgeOverTOCount;             // erases whose age reached N (ERS_SUS_TO_Time_MS)
extern size_t gnTESDeferSuspendCount;          // suspensions executed while T-ES was in D-ES mode
extern size_t gnESResumeCount;                 // ERS_FAST12_RESUME_PENALTY: erase resumes
extern size_t gnESNoProgressCount;             // ERS_FAST12_RESUME_PENALTY: erase suspended again within the penalty (no progress)


#endif // !DEFINITIONS_H
